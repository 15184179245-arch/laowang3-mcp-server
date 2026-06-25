"""老王3.0 MCP Server — 33 tools, 7-layer search, intent expansion, streamable-http on :8766."""
import sqlite3, time, os, re, sys, threading, logging.handlers
from typing import Any
from collections import OrderedDict
from functools import lru_cache
from fastmcp import FastMCP
import json as _json
import jieba, pypinyin

# Vector search dependencies (optional — server works without them)
try:
    from fastembed import TextEmbedding
    _HAVE_FASTEMBED = True
except ImportError:
    _HAVE_FASTEMBED = False
    TextEmbedding = None

try:
    import sqlite_vec
    _HAVE_SQLITE_VEC = True
except ImportError:
    _HAVE_SQLITE_VEC = False
    sqlite_vec = None

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "wujin.db")

# ─── Search Timeout ───────────────────────────────────────────────────────────

SEARCH_TIMEOUT_SECONDS = 5.0

class SearchTimeoutError(Exception):
    """Raised when a search exceeds the timeout limit."""
    pass

def _with_timeout(timeout: float, func, *args, **kwargs):
    """Run func in a thread with a timeout. Raises SearchTimeoutError on timeout."""
    result = [None]
    exception = [None]

    def target():
        try:
            result[0] = func(*args, **kwargs)
        except Exception as e:
            exception[0] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout)

    if t.is_alive():
        raise SearchTimeoutError(f"Operation timed out after {timeout}s")

    if exception[0] is not None:
        raise exception[0]

    return result[0]

SPEC_ALIASES = {
    "4分": "DN15", "6分": "DN20", "1寸": "DN25", "1.2寸": "DN32", "1.5寸": "DN40",
    "2寸": "DN50", "2.5寸": "DN65", "3寸": "DN80", "4寸": "DN100",
    # 电气穿线管规格（3分=9.5mm, 4分=12.7mm, 6分=19mm）
    "3分": "PVC电工管", "2分": "PVC穿线管",
    "不锈钢": "304", "不锈铁": "430",
    "M10": "M10*80", "M8": "M8*60", "M12": "M12*100",
    "2.5平方": "2.5mm²", "4平方": "4mm²", "6平方": "6mm²",
    # 灯具
    "E27": "螺口", "E14": "小螺口", "T8": "1.2米灯管",
    "射灯": "筒灯", "白光": "6500K", "暖白": "3000K", "暖光": "3000K",
    # 油漆
    "乳胶漆": "墙面漆", "18L": "大桶", "腻子": "补墙膏",
    # 水暖
    "PPR": "热熔管", "20mm": "4分管", "25mm": "6分管",
    # 消防
    "ABC灭火器": "干粉灭火器",
    # 文具
    "A4": "210*297mm", "A5": "148*210mm",
}
CROSS_SELL = {
    # 管件/五金
    "弯头": ["管箍", "三通", "生料带"], "三通": ["弯头", "管箍", "生料带"],
    "管": ["管箍", "弯头", "阀门"], "膨胀螺栓": ["钻头", "扳手"],
    "电线": ["开关", "插座", "接线端子", "胶布"], "开关": ["插座", "电线", "底盒"],
    "插座": ["开关", "电线", "底盒"], "球阀": ["生料带", "管箍"],
    "生料带": ["球阀", "弯头", "三通"], "螺丝刀": ["螺丝", "扳手"],
    # 水暖
    "水龙头": ["角阀", "软管", "生料带"], "角阀": ["软管", "水龙头"],
    "PPR管": ["管箍", "截止阀", "弯头"], "截止阀": ["PPR管", "管箍"],
    # 消防
    "灭火器": ["灭火器箱", "烟感报警器"], "消防水带": ["水带接头", "卡箍"],
    # 灯具
    "灯泡": ["灯头", "吸顶灯"], "灯管": ["灯架", "镇流器", "启辉器"],
    "LED": ["驱动电源", "开关"],
    # 油漆涂料
    "乳胶漆": ["滚筒刷", "油漆刷", "腻子粉", "砂纸"], "油漆刷": ["滚筒刷", "砂纸"],
    "滚筒刷": ["乳胶漆", "油漆刷"], "腻子粉": ["砂纸", "乳胶漆"],
    # 文具
    "签字笔": ["笔记本", "文件夹"], "美工刀": ["刀片", "剪刀"],
    "订书机": ["订书钉", "回形针"],
    # 办公
    "打印纸": ["档案盒", "文件架"], "白板笔": ["白板", "板擦"],
    # 日杂
    "垃圾袋": ["扫把簸箕套装", "抹布"], "洗洁精": ["抹布", "橡胶手套"],
    # 劳保
    "安全帽": ["劳保手套", "反光背心", "防护眼镜"], "口罩": ["防护眼镜", "耳塞"],
    # 锁具
    "门锁": ["合页", "门吸"], "挂锁": ["合页"],
    # 园艺
    "花园水管": ["水管喷头", "花洒喷头"],     "修枝剪": ["园艺铲", "手套"],
    # 调货/串货场景（客户需要留下联系方式）
    "调货": ["便签本", "签字笔"], "串货": ["便签本", "签字笔"],
    "暂时缺货": ["便签本", "签字笔"],
}
INTENT_MAP = {
    "装修": ["管件", "电线", "开关", "插座", "水管", "阀门", "灯具", "油漆"],
    "修水管": ["管件", "水管", "阀门", "生料带", "水龙头", "角阀", "软管"],
    "接电线": ["电线", "开关", "插座", "接线端子", "灯管", "灯泡"],
    "漏水": ["管件", "阀门", "生料带", "水管", "角阀", "水龙头", "软管"],
    "打孔": ["膨胀螺栓", "钻头", "螺丝", "膨胀管"],
    "消防": ["灭火器", "灭火器箱", "烟感报警器", "应急灯", "消防水带"],
    "安全": ["安全帽", "口罩", "防护眼镜", "反光背心", "安全绳", "劳保手套"],
    "文具": ["签字笔", "笔记本", "文件夹", "剪刀", "计算器", "订书机", "胶带"],
    "办公": ["打印纸", "订书机", "档案盒", "文件架", "白板笔"],
    "清洁": ["垃圾袋", "洗洁精", "抹布", "扫把簸箕套装", "橡胶手套", "保鲜膜"],
    "油漆": ["乳胶漆", "腻子粉", "砂纸", "滚筒刷", "油漆刷"],
    "灯具": ["灯泡", "吸顶灯", "灯管", "射灯", "灯带"],
    "锁具": ["门锁", "挂锁", "合页", "门吸", "抽屉锁"],
    "园艺": ["花园水管", "喷头", "园艺铲", "修枝剪", "花洒"],
}

# ─── 同义词扩展搜索 ──────────────────────────────────────────────────────────
# 阀门类、管件类、电气类、工具类、灯具类、建材类、口语化表达
SYNONYM_MAP = {
    # 阀门类
    "球阀": ["球形阀", "球心阀", "法兰球阀", "丝口球阀", "铜球阀", "不锈钢球阀"],
    "角阀": ["三角阀", "角形阀", "八字阀", "截止角阀", "快开角阀", "铜角阀"],
    "止回阀": ["逆止阀", "单向阀", "回流阀", "防回流阀", "止逆阀"],
    "减压阀": ["调压阀", "稳压阀", "压力调节阀"],
    "安全阀": ["泄压阀", "溢流阀", "安全泄压阀"],
    "闸阀": ["闸板阀", "闸门阀", "明杆闸阀", "暗杆闸阀"],
    "蝶阀": ["蝴蝶阀", "对夹蝶阀", "法兰蝶阀"],
    "截止阀": ["截门", "节流阀"],
    "电磁阀": ["电磁控制阀", "电动阀", "脉冲电磁阀"],
    "疏水阀": ["疏水器", "排水阀", "蒸汽疏水阀"],
    "排污阀": ["排泥阀", "放水阀", "泄水阀"],
    "调节阀": ["控制阀", "流量调节阀", "温度调节阀"],
    "针阀": ["针形阀", "微量调节阀"],
    "隔膜阀": ["膜片阀", "衬胶隔膜阀"],
    "旋塞阀": ["考克", "旋塞"],
    "浮球阀": ["浮球", "浮球开关阀"],
    "排气阀": ["自动排气阀", "放气阀", "暖气排气阀"],
    # 管件类
    "PVC管": ["PVC排水管", "PVC给水管", "塑料管", "pvc管材"],
    "PPR管": ["PPR给水管", "PPR热水管", "PPR冷水管", "热熔管"],
    "镀锌管": ["镀锌钢管", "白铁管", "镀锌水管"],
    "不锈钢管": ["不锈钢水管", "304不锈钢管"],
    "波纹管": ["波纹软管", "PE波纹管", "双壁波纹管"],
    "弯头": ["90度弯头", "45度弯头", "PVC弯头", "PPR弯头"],
    "三通": ["三通接头", "PVC三通", "PPR三通", "等径三通", "异径三通"],
    "直接": ["直接头", "管接头", "PVC直接", "PPR直接", "套管"],
    "大小头": ["变径", "异径接头", "变径接头"],
    "管箍": ["卡箍", "管卡", "管夹", "不锈钢管箍"],
    "法兰": ["法兰盘", "法兰片", "法兰接头"],
    "丝堵": ["管堵", "丝头堵", "封头", "管帽"],
    "活接": ["活接头", "由任", "油任"],
    "水龙头": ["龙头", "水嘴", "水阀", "菜盆龙头", "面盆龙头"],
    "花洒": ["花洒头", "淋浴花洒", "手持花洒", "顶喷花洒", "淋浴头"],
    "地漏": ["地漏芯", "防臭地漏", "T型地漏", "深水封地漏"],
    "下水管": ["下水道管", "排水管", "下水配件"],
    "存水弯": ["S弯", "P弯", "U型弯", "下水弯管"],
    "软管": ["不锈钢软管", "编织软管", "进水软管", "热水器软管"],
    "生料带": ["生胶带", "水胶带", "密封带", "PTFE带"],
    "玻璃胶": ["硅酮胶", "密封胶", "玻璃密封胶"],
    # 电气类
    "空气开关": ["空开", "空气断路器", "微型断路器"],
    "漏电保护器": ["漏保", "漏电开关", "漏电断路器"],
    "断路器": ["塑壳断路器", "万能式断路器"],
    "接触器": ["交流接触器", "直流接触器"],
    "继电器": ["中间继电器", "时间继电器", "热继电器"],
    "按钮开关": ["按钮", "启动按钮", "停止按钮", "急停按钮"],
    "时控开关": ["定时开关", "时间控制器", "定时器"],
    "配电箱": ["配电柜", "配电箱体", "强电箱", "弱电箱"],
    "熔断器": ["保险丝", "熔芯"],
    "电表": ["电能表", "电度表"],
    "电线": ["电缆线", "护套线", "铜芯线", "BVR线"],
    "电缆": ["电力电缆", "控制电缆", "通讯电缆"],
    "插座": ["电源插座", "五孔插座", "16A插座", "工业插座"],
    "插排": ["排插", "插线板", "接线板", "拖线板"],
    "接线端子": ["端子", "接线座", "接线排", "端子排"],
    "线槽": ["走线槽", "电缆槽", "PVC线槽"],
    "桥架": ["电缆桥架", "槽式桥架", "托盘式桥架"],
    # 工具类
    "扳手": ["活动扳手", "开口扳手", "梅花扳手", "套筒扳手"],
    "螺丝刀": ["起子", "改锥", "一字螺丝刀", "十字螺丝刀"],
    "钳子": ["尖嘴钳", "钢丝钳", "斜口钳", "剥线钳"],
    "电钻": ["手电钻", "冲击钻", "充电钻", "电锤"],
    "切割机": ["角磨机", "砂轮切割机", "型材切割机"],
    "电焊机": ["焊机", "电弧焊机", "二保焊机"],
    "锤子": ["铁锤", "羊角锤", "橡胶锤", "大锤"],
    "锯子": ["手锯", "钢锯", "木工锯"],
    "卷尺": ["钢卷尺", "皮尺", "测量尺"],
    "热熔器": ["热熔机", "PPR热熔器", "热熔焊机"],
    "管钳": ["管子钳", "链钳", "水管钳"],
    "万用表": ["万能表", "数字万用表"],
    "试电笔": ["电笔", "测电笔", "感应电笔"],
    "绝缘胶带": ["电工胶带", "PVC胶带"],
    "砂纸": ["砂布", "水磨砂纸", "干磨砂纸"],
    "刷子": ["油漆刷", "排刷", "毛刷", "钢丝刷"],
    "滚筒": ["油漆滚筒", "滚筒刷", "短毛滚筒"],
    "钻头": ["麻花钻头", "冲击钻头", "木工钻头", "合金钻头"],
    # 灯具类
    "吸顶灯": ["LED吸顶灯", "卧室吸顶灯", "客厅吸顶灯"],
    "LED灯泡": ["LED球泡", "LED球泡灯", "节能灯泡"],
    "灯管": ["日光灯管", "LED灯管", "T8灯管", "T5灯管"],
    "筒灯": ["LED筒灯", "嵌入式筒灯", "防雾筒灯"],
    "射灯": ["LED射灯", "轨道射灯", "COB射灯"],
    "投光灯": ["LED投光灯", "泛光灯", "户外投光灯"],
    "灯带": ["LED灯带", "灯条", "软灯带", "硬灯条"],
    "平板灯": ["LED面板灯", "集成吊顶灯"],
    "吊灯": ["吊装灯", "餐厅吊灯", "客厅吊灯"],
    "壁灯": ["墙壁灯", "LED壁灯"],
    "浴霸": ["浴霸灯", "风暖浴霸", "灯暖浴霸"],
    "应急灯": ["消防应急灯", "停电应急灯"],
    "灯头": ["灯座", "E27灯头", "E14灯头", "灯口"],
    "灯泡": ["白炽灯泡", "LED灯泡", "节能灯"],
    "镇流器": ["电子镇流器", "电感镇流器"],
    "驱动电源": ["LED驱动", "灯驱动", "恒流驱动"],
    # 建材类
    "膨胀螺丝": ["膨胀螺栓", "膨胀管", "化学锚栓", "拉爆螺丝"],
    "自攻螺丝": ["自攻钉", "自钻螺丝", "自钻自攻钉", "干壁钉"],
    "螺丝": ["螺钉", "螺栓", "机螺丝", "内六角螺丝"],
    "螺母": ["螺帽", "六角螺母", "锁紧螺母"],
    "垫圈": ["垫片", "弹垫", "平垫", "弹簧垫圈"],
    "铆钉": ["抽芯铆钉", "拉铆钉", "击芯铆钉"],
    "门锁": ["门锁芯", "球形锁", "执手锁", "防盗门锁", "智能锁"],
    "合页": ["铰链", "门合页", "不锈钢合页", "轴承合页"],
    "门吸": ["门碰", "地吸", "墙吸", "门挡"],
    "拉手": ["门拉手", "柜门拉手", "抽屉拉手"],
    "油漆": ["涂料", "乳胶漆", "墙面漆", "木器漆", "防锈漆"],
    "腻子粉": ["腻子", "墙面腻子", "耐水腻子"],
    "水泥": ["硅酸盐水泥", "普通水泥", "快干水泥"],
    "防水涂料": ["防水材料", "防水卷材", "防水胶"],
    "密封条": ["门封条", "窗户密封条", "橡胶密封条"],
    "发泡胶": ["聚氨酯发泡胶", "泡沫填缝剂", "发泡剂"],
    # 电气安装类（86盒/底盒/线管等）
    "86盒": ["单86盒", "双86盒", "86型底盒", "86型开关盒", "底盒", "暗盒", "线盒", "接线盒", "开关盒"],
    "单86盒": ["86盒", "底盒", "暗盒", "线盒", "接线盒", "86型底盒", "开关盒"],
    "双86盒": ["86盒", "底盒", "暗盒", "线盒", "接线盒", "86型底盒", "开关盒"],
    "王八盒": ["86盒", "底盒", "暗盒", "线盒", "接线盒", "八角盒"],
    "底盒": ["86盒", "暗盒", "线盒", "接线盒", "开关盒", "86型底盒"],
    "接线盒": ["86盒", "底盒", "暗盒", "线盒", "开关盒", "分线盒"],
    "PVC管": ["PVC线管", "PVC电工管", "PVC穿线管", "阻燃PVC管", "3分PVC管", "4分PVC管", "6分PVC管", "PVC管材"],
    "管接头": ["直接", "管接", "PVC管接头", "线管接头", "管箍", "直接头", "束节"],
    "锁扣": ["锁母", "锁紧螺母", "杯梳", "锁扣螺母", "PVC锁扣", "锁头"],
    "管卡": ["管卡子", "PVC管卡", "线管卡", "管夹", "管卡钉", "骑马卡"],
    "扣钉": ["管卡钉", "管卡炮钉", "骑马卡钉", "卡钉", "线卡"],
    "管卡炮钉": ["管卡钉", "扣钉", "炮钉", "卡钉枪钉"],
    "软管": ["波纹软管", "包塑软管", "蛇皮管", "金属软管", "PVC软管"],
    "腊管": ["黄腊管", "玻璃纤维管", "绝缘腊管", "腊线管"],
    "黄腊管": ["腊管", "玻璃纤维管", "绝缘管"],
    "12腊管": ["黄腊管", "腊管", "玻璃纤维管", "绝缘腊管"],
    "300*400多媒体": ["多媒体箱", "弱电箱", "信息箱"],
    "电缆5*10": ["电缆", "电力电缆", "橡套电缆"],
    "电缆5*10平方": ["电缆", "电力电缆", "橡套电缆"],
    "BV线 红色": ["电线", "BV单芯铜电线", "红色电线"],
    "BV线 蓝色": ["电线", "BV单芯铜电线", "蓝色电线"],
    "BV线 黄色": ["电线", "BV单芯铜电线", "黄色电线"],
    "护套线2*1.5": ["护套线", "RVV线", "双芯护套线"],
    "护套线2*1.5平方": ["护套线", "RVV线", "双芯护套线"],
    "防水包布": ["防水胶布", "防水胶带", "高压胶带", "绝缘防水胶带"],
    "灯头 灯泡": ["灯头", "灯泡", "螺口灯泡", "灯头灯泡套装"],
    "多媒体箱": ["弱电箱", "家居布线箱", "信息箱", "多媒体信息箱", "300*400多媒体箱"],
    "300*400多媒体": ["多媒体箱", "弱电箱", "信息箱", "家居布线箱"],
    "300×400多媒体": ["多媒体箱", "弱电箱", "信息箱", "家居布线箱"],
    "300*400多媒体箱": ["多媒体箱", "弱电箱", "信息箱"],
    "配电箱": ["电箱", "暗装电箱", "明装电箱", "强电箱", "照明箱", "PZ30", "暗箱电箱"],
    "电箱": ["配电箱", "照明箱", "暗装箱", "PZ30箱"],
    "电缆": ["电力电缆", "橡套电缆", "KVVP电缆", "控制电缆", "YJV电缆"],
    "电缆5*10": ["电缆", "电力电缆", "橡套电缆"],
    "网线": ["超五类网线", "六类网线", "网络线", "八芯网线", "双绞线"],
    "防水包布": ["防水胶布", "防水胶带", "高压胶带", "自粘胶带", "绝缘防水胶带"],
    "灯头 灯泡": ["灯头", "灯泡", "螺口灯泡", "灯头灯泡套装"],
    "灯头": ["灯泡", "灯座", "E27灯头", "螺口灯泡"],
    "护套线": ["RVV线", "护套电缆", "平行护套线", "双芯护套线"],
    "暗箱电箱": ["配电箱", "暗装电箱", "暗装箱", "电箱", "照明箱"],
    "断路器": ["微型断路器", "空开", "空气开关", "小型断路器"],
    "断路器2P": ["断路器", "空开", "空气开关", "2P断路器", "小型断路器"],
    "漏电保护": ["漏保", "漏电开关", "漏电断路器", "漏电保护器"],
    "单匹漏电保护": ["漏保", "漏电保护器", "漏电开关", "1P漏电", "单极漏电"],
    "单匹漏电保护 40A": ["漏保", "漏电保护器", "漏电开关", "1P漏电", "单极漏电"],
    "BV线": ["电线", "铜芯线", "BV电线", "硬线"],
    "BV线 红色": ["电线", "铜芯线", "红色电线", "红线"],
    # 口语化
    "龙头": ["水龙头", "水阀", "水嘴"],
    "管子": ["PVC管", "塑料管", "下水管"],
    "水管": ["PPR管", "热水管", "冷水管"],
    "开关": ["空气开关", "空开", "电闸"],
    "起子": ["螺丝刀", "改锥", "螺丝批"],
    "灯": ["灯泡", "电灯", "灯珠"],
    "日光灯": ["灯管", "灯棍"],
    "LED": ["LED灯", "节能灯"],
    "线": ["电线", "铜线"],
    "插排": ["插座", "插线板", "排插"],
    "阀": ["阀门", "水阀", "开关阀"],
    "喷头": ["花洒", "淋浴头"],
    "膨胀": ["膨胀螺丝", "涨塞", "塑料涨塞"],
    "胶": ["玻璃胶", "硅胶", "密封胶"],
    "漆": ["油漆", "涂料"],
    "尺": ["卷尺", "米尺", "量尺"],
    "锤": ["锤子", "榔头", "铁锤头"],
    "梯": ["梯子", "人字梯"],
    "锁": ["门锁", "锁头"],
}

# ─── 分类关键词映射（用于推断搜索词所属类别） ─────────────────────────────────
CATEGORY_KEYWORDS = {
    "阀门类": ["阀", "球阀", "角阀", "止回阀", "减压阀", "闸阀", "蝶阀", "截止阀",
               "电磁阀", "疏水阀", "排气阀", "安全阀", "浮球阀", "调节阀"],
    "管件类": ["管", "弯头", "三通", "管箍", "法兰", "丝堵", "活接", "直接",
               "大小头", "补芯", "水龙头", "花洒", "地漏", "下水", "存水弯",
               "软管", "生料带", "玻璃胶"],
    "电气类": ["开关", "插座", "电线", "电缆", "断路器", "空气开关", "漏电",
               "接触器", "继电器", "配电箱", "熔断器", "电表", "接线端子",
               "线槽", "桥架", "插排", "插头"],
    "工具类": ["扳手", "螺丝刀", "钳子", "电钻", "切割机", "电焊", "锤子",
               "锯子", "卷尺", "热熔器", "管钳", "万用表", "电笔", "绝缘胶带",
               "砂纸", "刷子", "滚筒", "钻头", "梯子", "工具箱"],
    "灯具类": ["灯", "LED", "吸顶灯", "灯管", "筒灯", "射灯", "投光灯",
               "灯带", "吊灯", "壁灯", "台灯", "浴霸", "应急灯", "路灯",
               "灯头", "灯泡", "镇流器", "驱动"],
    "建材类": ["螺丝", "螺栓", "螺母", "垫圈", "铆钉", "铁丝", "钢钉",
               "门锁", "合页", "门吸", "拉手", "锁具", "油漆", "腻子",
               "水泥", "沙子", "砖", "瓷砖", "地板", "石膏板", "铝扣板",
               "龙骨", "防水", "密封条", "发泡胶"],
}
# ─── 同义词扩展映射 ────────────────────────────────────────────────────────────
# 将用户口语化表达映射到数据库可搜索的标准词
SYNONYM_EXPANSIONS = {
    # 阀门类
    "球形阀": "球阀", "球心阀": "球阀", "法兰球阀": "球阀", "丝口球阀": "球阀",
    "三角阀": "角阀", "角形阀": "角阀", "八字阀": "角阀",
    "逆止阀": "止回阀", "单向阀": "止回阀", "回流阀": "止回阀", "防回流阀": "止回阀",
    "调压阀": "减压阀", "稳压阀": "减压阀", "压力调节阀": "减压阀",
    "泄压阀": "安全阀", "溢流阀": "安全阀",
    "闸板阀": "闸阀", "闸门阀": "闸阀",
    "蝴蝶阀": "蝶阀", "对夹蝶阀": "蝶阀",
    "截门": "截止阀", "节流阀": "截止阀",
    "电磁控制阀": "电磁阀", "电动阀": "电磁阀",
    "疏水器": "疏水阀", "排水阀": "疏水阀",
    "排泥阀": "排污阀", "放水阀": "排污阀",
    # 管件类
    "PVC排水管": "PVC管", "PVC给水管": "PVC管", "塑料管": "PVC管",
    "PPR给水管": "PPR管", "PPR热水管": "PPR管", "热熔管": "PPR管",
    "镀锌钢管": "镀锌管", "白铁管": "镀锌管",
    "不锈钢水管": "不锈钢管", "304不锈钢管": "不锈钢管",
    "波纹软管": "波纹管", "PE波纹管": "波纹管",
    "铝塑复合管": "铝塑管",
    # 弯头/三通/管箍
    "弯管": "弯头", "90度弯头": "弯头", "45度弯头": "弯头",
    "三叉": "三通", "三通接头": "三通",
    "管卡": "管箍", "管夹": "管箍", "管接头": "管箍",
    # 电气类
    "电线": "电线", "电缆线": "电线", "家用电线": "电线",
    "漏电开关": "漏电保护器", "空气开关": "断路器", "空开": "断路器",
    "插头": "插座", "排插": "插座", "插线板": "插座", "接线板": "插座",
    "电灯开关": "开关", "墙壁开关": "开关",
    # 灯具类
    "灯泡": "灯泡", "电灯泡": "灯泡", "led灯泡": "LED灯泡",
    "日光灯": "灯管", "荧光灯": "灯管", "T8灯管": "灯管",
    "射灯": "射灯", "筒灯": "筒灯", "天花灯": "筒灯",
    "吊灯": "吸顶灯", "顶灯": "吸顶灯", "吸顶灯": "吸顶灯",
    "灯带": "灯带", "LED灯带": "灯带",
    # 水龙头/花洒
    "龙头": "水龙头", "水嘴": "水龙头",
    "花洒头": "花洒", "淋浴头": "花洒", "莲蓬头": "花洒",
    # 密封/胶类
    "水胶带": "生料带", "密封带": "生料带", "防水胶带": "生料带", "白胶带": "生料带",
    "玻璃胶": "玻璃胶", "密封胶": "玻璃胶", "硅酮胶": "玻璃胶",
    "ab胶": "AB胶", "万能胶": "万能胶", "502胶": "万能胶",
    # 工具类
    "活动扳手": "扳手", "开口扳手": "扳手", "套筒扳手": "扳手",
    "尖嘴钳": "钳子", "老虎钳": "钳子", "钢丝钳": "钳子",
    "十字螺丝刀": "螺丝刀", "一字螺丝刀": "螺丝刀",
    # 螺丝螺栓
    "螺丝钉": "螺丝", "螺钉": "螺丝", "自攻钉": "自攻螺丝",
    "膨胀螺丝": "膨胀螺丝", "膨胀管": "膨胀螺丝", "涨栓": "膨胀螺丝",
    "螺帽": "螺母", "六角螺母": "螺母",
    # 地漏/下水
    "地漏": "地漏", "地面排水口": "地漏",
    "下水管": "下水管", "排水管": "下水管", "下水道管": "下水管",
    "存水弯": "存水弯", "S弯": "存水弯", "P弯": "存水弯",
    # 门锁/合页
    "门锁": "门锁", "室内门锁": "门锁", "防盗门锁": "门锁",
    "铰链": "合页", "门铰链": "合页",
    "门碰": "门吸", "门挡": "门吸",
    # 油漆涂料
    "墙漆": "乳胶漆", "墙面漆": "乳胶漆", "涂料": "乳胶漆",
    "腻子": "腻子粉", "补墙膏": "腻子粉",
    "砂布": "砂纸", "打磨纸": "砂纸",
    # 水表/电表
    "水表": "水表", "电表": "电表", "气表": "气表", "燃气表": "气表",
    # 电工穿管/线管配件
    "单86盒": "86盒", "双86盒": "86盒", "王八盒": "86盒",
    "12腊管": "黄腊管",
    "300*400多媒体": "多媒体箱", "300×400多媒体": "多媒体箱", "300*400多媒体箱": "多媒体箱",
    "300*400": "多媒体箱", "300×400": "多媒体箱",
    "电缆5*10": "电缆", "电缆5*10平方": "电缆",
    "护套线2*1.5": "护套线", "护套线2*1.5平方": "护套线",
    "16位暗箱电箱": "配电箱", "暗箱电箱": "配电箱", "16位电箱": "配电箱",
    "16位": "配电箱",
    "断路器2P": "断路器", "断路器2P 32A": "断路器",
    "单匹漏电保护": "漏电保护器", "单匹漏电保护 40A": "漏电保护器",
    "BV线 红色": "电线", "BV线 蓝色": "电线", "BV线 黄色": "电线",
    "BV线 6 平方 红色": "电线", "BV线 6 平方 兰色": "电线",
    "BV线 4 平方 红色": "电线",
    "BV线 2.5平方 红色": "电线", "BV线 2.5平方 蓝色": "电线", "BV线 2.5平方 黄色": "电线",
    "防水包布": "绝缘胶带",
    "灯头 灯泡": "灯泡",
    "3分 扣钉": "扣钉",
    "3分 管卡炮钉": "管卡",
    "3分 管接头": "管接头",
    "3分 锁扣": "锁扣",
    "3分 三通": "三通",
    "3分 软管": "软管",
    "3分 PVC管": "PVC管",
# 电工安装基础术语（搜索用）
    "86盒": "86", "王八盒": "86", "暗盒": "86暗盒PVC",
    "12腊": "黄腊管", "腊管": "黄腊管",
    "包布": "胶布", "防水包布": "防水胶布",
    "暗箱电箱": "配电箱",
    "2P32A": "32A",
    "单匹漏电": "漏保", "单匹": "漏保",
}

# ─── 搜索纠错模块 ──────────────────────────────────────────────────────────────

TYPO_CORRECTIONS = {
    "水笼头": "水龙头", "水龙投": "水龙头", "水拢头": "水龙头", "水隆头": "水龙头",
    "笼头": "龙头", "伐门": "阀门", "伐芯": "阀芯", "伐体": "阀体", "伐盖": "阀盖",
    "罚门": "阀门", "弯投": "弯头", "三通接投": "三通接头", "活接投": "活接头",
    "膨涨螺丝": "膨胀螺丝", "膨涨螺栓": "膨胀螺栓", "膨涨管": "膨胀管", "膨涨": "膨胀",
    "生料代": "生料带", "生料袋": "生料带", "生胶代": "生胶带", "水胶代": "水胶带",
    "玻璃交": "玻璃胶", "密封交": "密封胶", "防水交": "防水胶", "发泡交": "发泡胶",
    "PPR官": "PPR管", "PVC官": "PVC管", "下水官": "下水管", "排水官": "排水管",
    "灯炮": "灯泡", "电现": "电线", "电限": "电线", "电献": "电线",
    "开棺": "开关", "开官": "开关", "开观": "开关", "差座": "插座", "插做": "插座",
    "短路器": "断路器", "段路器": "断路器", "空气开官": "空气开关",
    "灯官": "灯管", "灯冠": "灯管", "电占": "电钻", "电赞": "电钻",
    "绝源胶带": "绝缘胶带", "绝源": "绝缘",
    "班手": "扳手", "搬手": "扳手", "板手": "扳手",
    "罗丝刀": "螺丝刀", "罗丝": "螺丝", "罗栓": "螺栓", "罗母": "螺母", "罗帽": "螺帽",
    "钳之": "钳子", "切个机": "切割机", "角摸机": "角磨机", "沙纸": "砂纸", "沙布": "砂布",
    "钻投": "钻头", "锤之": "锤子",
    "吸定灯": "吸顶灯", "桶灯": "筒灯", "通灯": "筒灯", "社灯": "射灯",
    "头光灯": "投光灯", "灯代": "灯带", "灯待": "灯带", "浴坝": "浴霸", "振流器": "镇流器",
    "自攻罗丝": "自攻螺丝", "膨胀罗丝": "膨胀螺丝", "膨胀罗栓": "膨胀螺栓",
    "们锁": "门锁", "门索": "门锁", "合叶": "合页", "和页": "合页",
    "们吸": "门吸", "门西": "门吸", "逆子粉": "腻子粉", "泥子粉": "腻子粉",
    "花撒": "花洒", "地楼": "地漏", "地陋": "地漏", "水标": "水表", "电标": "电表",
    "卷迟": "卷尺", "铝扣班": "铝扣板", "马痛": "马桶", "马捅": "马桶",
    "面旁": "面盆", "面盘": "面盆", "玉坝": "浴霸", "鱼霸": "浴霸",
    "花蓝": "花篮", "花兰": "花篮", "三角伐": "三角阀",
    "法蓝": "法兰", "法拦": "法兰", "止会阀": "止回阀", "减呀阀": "减压阀",
}

HOMOPHONE_CORRECTIONS = {
    ("代", "生料"): ("带", "生料带"), ("代", "水胶"): ("带", "水胶带"),
    ("代", "灯"): ("带", "灯带"), ("代", "胶"): ("带", "胶带"),
    ("伐", "门"): ("阀", "阀门"), ("伐", "芯"): ("阀", "阀芯"),
    ("伐", "球"): ("阀", "球阀"), ("伐", "角"): ("阀", "角阀"),
    ("投", "弯"): ("头", "弯头"), ("投", "接"): ("头", "接头"),
    ("投", "钻"): ("头", "钻头"), ("笼", "水"): ("龙", "水龙头"),
    ("炮", "灯"): ("泡", "灯泡"), ("现", "电"): ("线", "电线"),
    ("棺", "开"): ("关", "开关"), ("官", "开"): ("关", "开关"),
    ("占", "电"): ("钻", "电钻"), ("源", "绝"): ("缘", "绝缘"),
    ("做", "插"): ("座", "插座"), ("差", "座"): ("插", "插座"),
    ("班", "手"): ("扳", "扳手"), ("搬", "手"): ("扳", "扳手"),
    ("罗", "丝"): ("螺", "螺丝"), ("罗", "栓"): ("螺", "螺栓"),
    ("沙", "纸"): ("砂", "砂纸"), ("之", "钳"): ("子", "钳子"),
    ("之", "锤"): ("子", "锤子"), ("定", "吸"): ("顶", "吸顶灯"),
    ("桶", "灯"): ("筒", "筒灯"), ("社", "灯"): ("射", "射灯"),
    ("待", "灯"): ("带", "灯带"), ("坝", "浴"): ("霸", "浴霸"),
    ("振", "流"): ("镇", "镇流器"), ("叶", "合"): ("页", "合页"),
    ("旁", "面"): ("盆", "面盆"), ("盘", "面"): ("盆", "面盆"),
    ("蓝", "花"): ("篮", "花篮"), ("登", "泡"): ("灯", "灯泡"),
    ("登", "管"): ("灯", "灯管"), ("曹", "线"): ("槽", "线槽"),
}

PINYIN_CORRECTIONS = {
    "shuilongtou": "水龙头", "longtou": "龙头", "famen": "阀门",
    "qiufa": "球阀", "jiaofa": "角阀", "wantou": "弯头", "santong": "三通",
    "shengliaodai": "生料带", "boliqiao": "玻璃胶", "huasa": "花洒",
    "dengpao": "灯泡", "dengguan": "灯管", "dianxian": "电线",
    "kaiguan": "开关", "chazuo": "插座", "duanluqi": "断路器",
    "banshou": "扳手", "luosidao": "螺丝刀", "qianzi": "钳子",
    "dianzuan": "电钻", "qiegeji": "切割机", "chuizi": "锤子",
    "xidingdeng": "吸顶灯", "tongdeng": "筒灯", "shadeng": "射灯",
    "pengzhangluosi": "膨胀螺丝", "mensuo": "门锁",
    "matong": "马桶", "mianpen": "面盆", "yuba": "浴霸",
    "dilou": "地漏", "jiaofamen": "角阀", "ruangao": "软管",
    "guasuo": "挂锁", "bimenqi": "闭门器", "huagui": "滑轨",
    "zhoucheng": "轴承", "jiaoma": "角码", "kongkai": "空开",
}

def _correct_search_query(keyword: str) -> tuple[str, str | None]:
    """Correct typos, homophones, and pinyin in search query. Returns (corrected, hint)."""
    kw = keyword.strip()
    if not kw:
        return kw, None

    # Layer 1: Full typo match
    if kw in TYPO_CORRECTIONS:
        corrected = TYPO_CORRECTIONS[kw]
        return corrected, f'您是不是要找"{corrected}"？'

    # Layer 2: Substring typo replacement
    corrected = kw
    changed = False
    for wrong, right in sorted(TYPO_CORRECTIONS.items(), key=lambda x: -len(x[0])):
        if wrong in corrected:
            corrected = corrected.replace(wrong, right)
            changed = True
    if changed:
        return corrected, f'已为您纠正为"{corrected}"'

    # Layer 3: Homophone replacement
    for (char, context), (replacement, full) in HOMOPHONE_CORRECTIONS.items():
        if context in kw and char in kw:
            pattern = context + char
            if pattern in kw:
                corrected = kw.replace(pattern, context + replacement)
                return corrected, f'已为您替换同音字，搜索"{corrected}"'

    # Layer 4: Pinyin match
    kw_lower = kw.lower().strip()
    if kw_lower in PINYIN_CORRECTIONS:
        corrected = PINYIN_CORRECTIONS[kw_lower]
        return corrected, f'拼音识别为"{corrected}"'

    # Layer 5: Fuzzy pinyin match (edit distance <= 2)
    if kw_lower.isascii() and kw_lower.isalpha() and len(kw_lower) >= 3:
        best_match = None
        best_dist = 999
        for py, zh in PINYIN_CORRECTIONS.items():
            dist = _levenshtein(kw_lower, py)
            if dist < best_dist and dist <= 2:
                best_dist = dist
                best_match = zh
        if best_match:
            return best_match, f'拼音识别为"{best_match}"'

    return kw, None

def _levenshtein(a: str, b: str) -> int:
    """Levenshtein edit distance."""
    m, n = len(a), len(b)
    if m > n:
        return _levenshtein(b, a)
    prev = list(range(m + 1))
    for j in range(1, n + 1):
        curr = [j] + [0] * m
        for i in range(1, m + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            curr[i] = min(prev[i] + 1, curr[i - 1] + 1, prev[i - 1] + cost)
        prev = curr
    return prev[m]

def _build_synonym_index():
    """Pre-compute reverse synonym index at startup for O(1) lookup."""
    # key -> list of expanded terms (direct + substring matches)
    _direct = {}  # exact key match
    _reverse = {}  # value -> key (for reverse lookup)
    for k, v in SYNONYM_EXPANSIONS.items():
        _direct.setdefault(k, []).append(v)
        _reverse.setdefault(v, []).append(k)
    # Build substring match index: for each key, find all keys that contain it or are contained
    _substring = {}
    all_keys = list(SYNONYM_EXPANSIONS.keys())
    for k in all_keys:
        matches = []
        for other in all_keys:
            if k != other and (k in other or other in k):
                matches.append(other)
                matches.append(SYNONYM_EXPANSIONS[other])
        if matches:
            _substring[k] = list(dict.fromkeys(matches))
    return _direct, _reverse, _substring

_SYNONYM_DIRECT, _SYNONYM_REVERSE, _SYNONYM_SUBSTRING = _build_synonym_index()

def _expand_colloquial(keyword: str) -> list[str]:
    """Colloquial→standard expansion from SYNONYM_EXPANSIONS via pre-computed index."""
    kw = keyword.strip()
    if not kw:
        return []
    terms = [kw]
    if kw in _SYNONYM_DIRECT:
        for v in _SYNONYM_DIRECT[kw]:
            if v not in terms:
                terms.append(v)
    if kw in _SYNONYM_REVERSE:
        for v in _SYNONYM_REVERSE[kw]:
            if v not in terms:
                terms.append(v)
    if kw in _SYNONYM_SUBSTRING:
        for v in _SYNONYM_SUBSTRING[kw]:
            if v not in terms:
                terms.append(v)
    # SPEC_ALIASES direct (small dict, OK to iterate)
    if kw in SPEC_ALIASES:
        terms.append(SPEC_ALIASES[kw])
    for alias_key, alias_val in SPEC_ALIASES.items():
        if alias_key in kw and alias_val not in terms:
            terms.append(alias_val)
    return terms[:10]  # cap at 10 expansions

INSTALL_TIPS = {
    "弯头": "弯头用于管道转弯处。安装时注意水流方向，缠绕生料带3-5圈确保密封。",
    "三通": "三通用于管道分支。安装前清理管口毛刺，涂抹PVC胶水或缠绕生料带。",
    "球阀": "球阀手柄与管道平行时为开启状态，垂直为关闭。安装后请全开/全关测试。",
    "生料带": "生料带顺时针缠绕在螺纹上，缠绕3-5圈即可。过厚会导致接头开裂。",
    "膨胀螺栓": "先在墙体钻与膨胀管等深的孔，清理孔内粉末，敲入膨胀管再拧紧螺母。",
    "电线": "接线前先断电。剥线长度约1cm，确保铜芯完全插入接线端子，无裸露。",
    "开关": "开关安装时注意火线接L端，零线接N端。安装后测试通断是否正常。",
    "插座": "插座安装左零右火上接地。使用前用验电笔测试确认接线正确。",
    # 水暖
    "水龙头": "安装前先关闭总阀，在螺纹上顺时针缠绕生料带15-20圈，用扳手拧紧即可。",
    "角阀": "角阀安装时注意进出水方向，缠绕生料带10-15圈，扳手适度拧紧，过紧会导致开裂。",
    "PPR管": "PPR管热熔温度260°C，管口和接头同时加热5-8秒，插入后保持10秒不动。",
    "软管": "不锈钢软管安装时不要扭曲，手拧紧后再用扳手带1/4圈即可，过紧会损坏密封圈。",
    # 消防
    "灭火器": "灭火器应挂在墙上或放在灭火器箱内，每月检查压力表指针是否在绿色区域。",
    "烟感报警器": "安装在天花板中央，每月测试一次，电池每年更换一次。",
    "应急灯": "应急灯安装高度2.2-2.5m，每月断电测试一次，确保持续照明时间≥90分钟。",
    # 灯具
    "灯泡": "更换灯泡前先断电，螺口灯泡顺时针拧紧，勿用手直接触摸灯珠。",
    "吸顶灯": "安装前先断电，固定底座后再接线，最后扣上面罩。注意防火。",
    "灯管": "安装灯管时注意两端对准灯座，旋转90度锁定。废旧灯管含有汞，需回收。",
    # 油漆
    "乳胶漆": "施工前保持墙面干燥平整，先刷底漆再刷面漆。每遍间隔2-4小时。",
    "腻子粉": "腻子粉按比例加水搅拌，静置5分钟后使用。每遍厚度不超过2mm。",
    # 文具/办公
    "订书机": "装订时轻轻按压，双层纸张要对齐。订书钉用完及时补充。",
    "美工刀": "使用美工刀时刀片伸出1-2格即可，用完及时收回。更换刀片使用尾部折刀器。",
    # 日杂
    "保鲜膜": "保鲜膜使用时撕取适当长度，紧贴食物表面包裹。避免接触明火。",
    "洗洁精": "洗洁精稀释后使用，戴橡胶手套避免皮肤直接接触。",
    # 劳保
    "安全帽": "安全帽佩戴时调整内衬至合适松紧，帽带系紧。使用期限不超过2.5年。",
    "安全绳": "安全绳使用前检查有无磨损，高挂低用，严禁打结。承重不超过额定值。",
    # 锁具
    "门锁": "安装门锁时先确定开孔位置，锁芯居中。安装后测试把手转动是否灵活。",
    "挂锁": "挂锁使用前在锁芯内滴少量润滑油，防止生锈卡死。",
    # 园艺
    "修枝剪": "修枝剪使用后清洁刀片，涂抹防锈油。修剪时45度斜剪促进伤口愈合。",
    "花园水管": "水管用完后排空管内积水，避免冬季冻裂。存放在阴凉处防止老化。",
    # 搜索提示（不能说没有）
    "搜索不到": "如果搜索不到，尝试用更通用的名称（如'弯头'代替'不锈钢弯头DN15'）",
    "没有库存": "如果确实没有库存，礼貌建议调货选项。调货通常2-5天，需要记录客户联系方式。",
    "调货": "调货通常2-5天，需要记录客户联系方式以便到货通知。",
}

mcp = FastMCP("老王3.0-五金店")
START_TIME = time.time()
_local = threading.local()
_embedding_model = None

# ─── Python-side LRU Cache ────────────────────────────────────────────────────

class _SearchLRUCache:
    """进程内LRU缓存，用于热点搜索结果。O(1) get/put。"""

    def __init__(self, maxsize: int = 1000, ttl_seconds: float = 600):
        self._cache: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._maxsize = maxsize
        self._ttl = ttl_seconds
        self._hits = 0
        self._misses = 0
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                self._misses += 1
                return None
            ts, value = entry
            if time.time() - ts > self._ttl:
                del self._cache[key]
                self._misses += 1
                return None
            # Move to end (most recently used)
            self._cache.move_to_end(key)
            self._hits += 1
            return value

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                self._cache[key] = (time.time(), value)
            else:
                if len(self._cache) >= self._maxsize:
                    self._cache.popitem(last=False)
                self._cache[key] = (time.time(), value)

    def stats(self) -> dict:
        with self._lock:
            total = self._hits + self._misses
            return {
                "size": len(self._cache),
                "maxsize": self._maxsize,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / total, 3) if total > 0 else 0,
            }

_search_cache = _SearchLRUCache(maxsize=1000, ttl_seconds=600)

def _cache_key(keyword: str, limit: int) -> str:
    return f"{keyword.strip().lower()}:{limit}"

def get_embedding_model():
    global _embedding_model
    if _embedding_model is None and _HAVE_FASTEMBED:
        _embedding_model = TextEmbedding(
            model_name="BAAI/bge-small-zh-v1.5",
            max_length=512
        )
    return _embedding_model

def get_db() -> sqlite3.Connection:
    if not hasattr(_local, "conn") or _local.conn is None:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA cache_size=-8000")       # 8MB page cache
        conn.execute("PRAGMA mmap_size=268435456")     # 256MB mmap
        conn.execute("PRAGMA temp_store=MEMORY")       # temp tables in RAM
        conn.execute("PRAGMA synchronous=NORMAL")      # WAL mode下安全且更快
        conn.execute("PRAGMA busy_timeout=5000")         # 并发写等待5秒
        # Load sqlite-vec extension (non-fatal if unavailable)
        if _HAVE_SQLITE_VEC:
            try:
                conn.enable_load_extension(True)
                sqlite_vec.load(conn)
                conn.enable_load_extension(False)
            except Exception:
                pass
        _local.conn = conn
    return _local.conn

def db_warmup():
    db = get_db()
    cols = [d[1] for d in db.execute("PRAGMA table_info(products)").fetchall()]
    if "pinyin" not in cols:
        print("  添加 pinyin 列...")
        db.execute("ALTER TABLE products ADD COLUMN pinyin TEXT")
    if "initials" not in cols:
        print("  添加 initials 列...")
        db.execute("ALTER TABLE products ADD COLUMN initials TEXT")
    if "location" not in cols:
        print("  添加 location 列...")
        db.execute("ALTER TABLE products ADD COLUMN location TEXT")
    rows = db.execute("SELECT id, name, spec FROM products WHERE pinyin IS NULL OR initials IS NULL").fetchall()
    for row in rows:
        text = f"{row['name']} {row['spec'] or ''}"
        py = " ".join(pypinyin.lazy_pinyin(text))
        init = "".join(pypinyin.lazy_pinyin(text, style=pypinyin.Style.FIRST_LETTER))
        db.execute("UPDATE products SET pinyin=?, initials=? WHERE id=?", (py, init, row["id"]))
    # Update product locations if not set
    locs = {
        1: "A-1-2-3", 2: "A-1-2-4", 3: "A-1-3-1", 4: "B-2-1-1", 5: "B-2-3-5",
        6: "C-1-1-2", 7: "C-1-1-3", 8: "D-2-1-1", 9: "D-2-2-3",
        10: "E-1-1-1", 11: "E-1-1-2", 12: "A-2-1-1", 13: "A-2-1-2",
        14: "A-1-1-5", 15: "E-2-3-2",
    }
    for pid, loc in locs.items():
        db.execute("UPDATE products SET location=? WHERE id=? AND location IS NULL", (loc, pid))
    db.commit()
    # Vector search: create vec0 table if supported
    if _HAVE_SQLITE_VEC:
        try:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS products_vec USING vec0("
                       "product_id INTEGER PRIMARY KEY,"
                       "embedding float[512] distance_metric=cosine"
                       ")")
            db.commit()
            _index_vectors()
        except Exception as e:
            print(f"  [vector] vec0 setup failed: {e}")
    # Memories table for long-term memory system
    db.execute("""
        CREATE TABLE IF NOT EXISTS memories (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            context TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_memories_key ON memories(key)")
    # Performance indexes for search acceleration
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_name ON products(name)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_category ON products(category)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_pinyin ON products(pinyin)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_initials ON products(initials)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_barcode ON products(barcode)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_products_spec ON products(spec)")
    db.commit()
    jieba.initialize()
    cnt = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    print(f"  数据库就绪: {cnt} 个商品 ({os.path.getsize(DB_PATH)/1024:.1f} KB)", file=sys.stderr)
    # Phase 2: golden assets tables
    for tbl in ["synonym_groups","knowledge_base","typo_mappings","homophone_mappings","pinyin_mappings","recommendation_rules","intent_scenarios","product_names","brands"]:
        try:
            c = db.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
            if c:
                print(f"    {tbl}: {c} 条", file=sys.stderr)
        except Exception:
            pass
    # Load SQLite correction data into memory dicts (extends hardcoded ones)
    _load_corrections_from_db(db)

def _load_corrections_from_db(db):
    """Load typo/homophone/pinyin corrections from SQLite into memory dicts."""
    try:
        rows = db.execute("SELECT wrong, correct FROM typo_mappings").fetchall()
        _prev = len(TYPO_CORRECTIONS)
        for r in rows:
            TYPO_CORRECTIONS[r["wrong"]] = r["correct"]
        added = len(TYPO_CORRECTIONS) - _prev
        if added:
            print(f"  从DB加载错别字纠正: +{added}条(共{len(TYPO_CORRECTIONS)}条)", file=sys.stderr)
    except Exception:
        pass
    try:
        rows = db.execute("SELECT char, replacement, context FROM homophone_mappings").fetchall()
        _prev = len(HOMOPHONE_CORRECTIONS)
        for r in rows:
            key = (r["char"], r["context"])
            val = (r["replacement"], f"{r['context']}{r['replacement']}")
            HOMOPHONE_CORRECTIONS[key] = val
        added = len(HOMOPHONE_CORRECTIONS) - _prev
        if added:
            print(f"  从DB加载同音字纠正: +{added}条(共{len(HOMOPHONE_CORRECTIONS)}条)", file=sys.stderr)
    except Exception:
        pass
    try:
        rows = db.execute("SELECT pinyin, chinese FROM pinyin_mappings").fetchall()
        _prev = len(PINYIN_CORRECTIONS)
        for r in rows:
            PINYIN_CORRECTIONS[r["pinyin"]] = r["chinese"]
        added = len(PINYIN_CORRECTIONS) - _prev
        if added:
            print(f"  从DB加载拼音映射: +{added}条(共{len(PINYIN_CORRECTIONS)}条)", file=sys.stderr)
    except Exception:
        pass

# ─── Vector Search ──────────────────────────────────────────────────────────────

def _index_vectors():
    """Generate embeddings for all products and store in sqlite-vec vec0 table."""
    if not _HAVE_SQLITE_VEC or not _HAVE_FASTEMBED:
        return
    db = get_db()
    try:
        count = db.execute("SELECT COUNT(*) FROM products_vec").fetchone()[0]
        total = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        if count >= total:
            return  # Already indexed
    except Exception:
        return  # Table doesn't exist yet
    rows = db.execute("SELECT id, name, spec, category, brand, description FROM products").fetchall()
    model = get_embedding_model()
    if model is None:
        return
    for row in rows:
        text = f"{row['name']} {row['spec'] or ''} {row['category'] or ''} {row['brand'] or ''} {row['description'] or ''}"
        vectors = list(model.embed(text))
        if vectors:
            vec = vectors[0]
            db.execute("INSERT OR REPLACE INTO products_vec (product_id, embedding) VALUES (?, ?)",
                       (row["id"], vec))
    db.commit()
    indexed = db.execute("SELECT COUNT(*) FROM products_vec").fetchone()[0]
    print(f"  [vector] Indexed {indexed}/{len(rows)} products", file=sys.stderr)

def _vector_search(kw: str, limit: int) -> list[dict]:
    """KNN semantic search via sqlite-vec. Returns [] if unavailable or no matches."""
    if not _HAVE_SQLITE_VEC or not _HAVE_FASTEMBED:
        return []
    model = get_embedding_model()
    if model is None:
        return []
    try:
        vectors = list(model.embed(kw))
        if not vectors:
            return []
        query_vec = vectors[0]
        db = get_db()
        rows = db.execute(
            "SELECT v.product_id, v.distance, p.* FROM products_vec v "
            "JOIN products p ON p.id = v.product_id "
            "WHERE v.embedding MATCH ? AND k = ? "
            "ORDER BY v.distance",
            (query_vec, limit * 2)
        ).fetchall()
        max_distance = 0.57
        results = []
        for r in rows:
            d = dict(r)
            dist = d.pop("distance")
            d["_vec_distance"] = dist
            if dist < max_distance:
                results.append(d)
        return results[:limit]
    except Exception:
        return []

def _vector_search_with_timeout(kw: str, limit: int, timeout: float = 3.0) -> list[dict]:
    """Vector search with timeout protection. Returns [] if timeout or unavailable."""
    import concurrent.futures
    if not _HAVE_SQLITE_VEC or not _HAVE_FASTEMBED:
        return []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_vector_search, kw, limit)
            return future.result(timeout=timeout)
    except (concurrent.futures.TimeoutError, Exception):
        return []

def _rrf_fuse(fts_results: list[dict], vec_results: list[dict], limit: int, k: int = 60) -> list[dict]:
    """Reciprocal Rank Fusion: combine FTS5 and vector results by rank position."""
    if not vec_results and not fts_results:
        return []
    if not vec_results:
        return fts_results[:limit]
    if not fts_results:
        return vec_results[:limit]
    fts_ranks = {r["id"]: i + 1 for i, r in enumerate(fts_results)}
    vec_ranks = {r["id"]: i + 1 for i, r in enumerate(vec_results)}
    all_ids = set(fts_ranks.keys()) | set(vec_ranks.keys())
    rrf_scores = {}
    for doc_id in all_ids:
        score = 0.0
        if doc_id in fts_ranks:
            score += 1.0 / (k + fts_ranks[doc_id])
        if doc_id in vec_ranks:
            score += 1.0 / (k + vec_ranks[doc_id])
        rrf_scores[doc_id] = score
    ranked_ids = sorted(rrf_scores.keys(), key=lambda x: rrf_scores[x], reverse=True)
    result_map = {r["id"]: r for r in fts_results}
    for r in vec_results:
        if r["id"] not in result_map:
            result_map[r["id"]] = r
    combined = []
    for doc_id in ranked_ids[:limit]:
        combined.append(dict(result_map[doc_id]))
    return combined

# ─── Server Metrics ──────────────────────────────────────────────
# Thread-safe counters for health monitoring
_metrics_lock = threading.Lock()
_request_count = 0
_error_count = 0

def _inc_req():
    global _request_count
    with _metrics_lock:
        _request_count += 1

def _inc_err():
    global _error_count
    with _metrics_lock:
        _error_count += 1

def _ok(data, **extra):
    _inc_req()
    return {"success": True, "data": data, "error": None, **extra}

def _err(msg, code="UNKNOWN", user_message="系统异常，请稍后再试"):
    _inc_err()
    return {"success": False, "data": None, "error": msg, "error_code": code, "user_message": user_message}

def _err_not_found(msg="没找到"):
    return _err(msg, "NOT_FOUND", "没找到这个产品，换个词试试")
def _err_db(msg="数据库异常"):
    return _err(msg, "DB_ERROR", "系统忙，稍后再试试")
def _err_timeout(msg="搜索超时"):
    return _err(msg, "TIMEOUT", "搜得有点久，换个短点的词试试")
def _rows(rs):
    return [dict(r) for r in rs]

def _normalize_keyword(kw: str) -> str:
    result = []
    for ch in kw:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            result.append(chr(code - 0xFEE0))
        elif code == 0x3000:
            result.append(' ')
        else:
            result.append(ch)
    kw = "".join(result)
    kw = re.sub(r'[×xX＊*]', '*', kw)
    kw = re.sub(r'\s+', ' ', kw).strip()
    return kw

# ─── Pinyin Cache (thread-safe, LRU bounded) ────────────────────

_cache_lock = threading.Lock()
_pinyin_cache: dict[str, str] = {}
_pinyin_initials_cache: dict[str, str] = {}
_PINYIN_CACHE_MAX = 10000

def _cached_pinyin(text: str) -> str:
    if not text:
        return ""
    key = text.strip().lower()
    with _cache_lock:
        if key in _pinyin_cache:
            return _pinyin_cache[key]
    has_chinese = any('\u4e00' <= ch <= '\u9fff' for ch in text)
    if has_chinese:
        result = " ".join(pypinyin.lazy_pinyin(text.strip()))
    else:
        result = re.sub(r'\s+', ' ', text.strip().lower())
    with _cache_lock:
        if len(_pinyin_cache) >= _PINYIN_CACHE_MAX:
            _pinyin_cache.clear()
        _pinyin_cache[key] = result
    return result

def _cached_pinyin_initials(text: str) -> str:
    if not text:
        return ""
    key = text.strip().lower()
    with _cache_lock:
        if key in _pinyin_initials_cache:
            return _pinyin_initials_cache[key]
    has_chinese = any('\u4e00' <= ch <= '\u9fff' for ch in text)
    if has_chinese:
        result = "".join(pypinyin.lazy_pinyin(text.strip(), style=pypinyin.Style.FIRST_LETTER))
    else:
        result = re.sub(r'\s+', '', text.strip().lower())
    with _cache_lock:
        if len(_pinyin_initials_cache) >= _PINYIN_CACHE_MAX:
            _pinyin_initials_cache.clear()
        _pinyin_initials_cache[key] = result
    return result

# Columns returned by search queries (avoids SELECT * overhead)
_SEARCH_COLS = "id,barcode,name,spec,category,brand,description,unit,sell_price,cost_price,stock_qty,warehouse,pinyin,initials,location"

def _rank_results(results: list[dict[str, Any]], keyword: str) -> list[dict[str, Any]]:
    """Rank search results by relevance scoring.

    Scoring tiers:
      - Name exact match (case-insensitive): 100
      - Name contains keyword: 80
      - Category match: 60
      - Brand match: 50
      - Stock > 0 bonus: +10
      - Pinyin match: 30
    """
    if not results or not keyword:
        return results

    kw = keyword.strip().lower()
    kw_pinyin = _cached_pinyin(kw)

    def _score(item: dict[str, Any]) -> float:
        name = (item.get("name") or "").lower()
        category = (item.get("category") or "").lower()
        brand = (item.get("brand") or "").lower()
        pinyin = (item.get("pinyin") or "").lower()
        stock = item.get("stock_qty") or 0

        score = 0.0

        # Tier 1: Name exact match → 100
        if name == kw:
            score = 100.0
        # Tier 2: Name contains keyword → 80
        elif kw in name:
            score = 80.0
        # Tier 3: Category match → 60
        elif kw in category or category == kw:
            score = 60.0
        # Tier 4: Brand match → 50
        elif kw in brand:
            score = 50.0
        # Tier 5: Pinyin match → 30 (exact pinyin match → 90)
        elif kw_pinyin and kw_pinyin in pinyin:
            # Check if pinyin without spaces exactly matches
            pinyin_clean = pinyin.replace(" ", "")
            kw_clean = kw_pinyin.replace(" ", "")
            if pinyin_clean.startswith(kw_clean):
                score = 90.0  # Exact pinyin prefix match
            else:
                score = 30.0  # Partial pinyin match

        # Bonus: In-stock items get +10
        if stock > 0:
            score += 10.0

        return score

    return sorted(results, key=_score, reverse=True)


def _search_single(keyword: str, limit: int) -> list[dict[str, Any]]:
    """7-layer search degradation chain with LRU cache and relevance ranking."""
    kw = _normalize_keyword(keyword)
    if not kw:
        return []
    # Check process-level LRU cache first
    ck = _cache_key(kw, limit)
    cached = _search_cache.get(ck)
    if cached is not None:
        return cached
    db = get_db()
    # 1: Exact match — split OR into two queries to use idx_products_name / idx_products_barcode
    #    (SQLite cannot use indexes efficiently with OR across different columns)
    r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name=? COLLATE NOCASE LIMIT ?", (kw, limit)).fetchall())
    if not r:
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode=? COLLATE NOCASE LIMIT ?", (kw, limit)).fetchall())
    if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
    # 2: LIKE fuzzy (name, spec, barcode) — split OR for index usage
    r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT ?", (f"%{kw}%", limit)).fetchall())
    if not r:
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE spec LIKE ? LIMIT ?", (f"%{kw}%", limit)).fetchall())
    if not r:
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode LIKE ? LIMIT ?", (f"%{kw}%", limit)).fetchall())
    if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
    # 3 + 3.5: FTS5 + Vector semantic search (RRF fusion)
    fts_results = []
    try:
        pcols = ",".join(f"p.{c}" for c in _SEARCH_COLS.split(","))
        fts_results = _rows(db.execute(f"SELECT {pcols} FROM products p JOIN products_fts f ON p.id=f.rowid WHERE products_fts MATCH ? ORDER BY rank LIMIT ?", (" OR ".join(kw.split()), limit)).fetchall())
    except Exception:
        pass
    vec_results = _vector_search_with_timeout(kw, limit, timeout=3.0)
    if fts_results or vec_results:
        result = _rrf_fuse(fts_results, vec_results, limit)
        result = _rank_results(result, kw)
        _search_cache.put(ck, result)
        return result
    # 4: Pinyin full — uses idx_products_pinyin
    kw_py = _cached_pinyin(kw)
    if kw_py:
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE pinyin LIKE ? LIMIT ?", (f"%{kw_py}%", limit)).fetchall())
        if not r:
            # Try without spaces (for input like 'shengliaodai' matching 'sheng liao dai')
            kw_py_nospace = kw_py.replace(" ", "")
            if kw_py_nospace != kw_py:
                r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE REPLACE(pinyin,' ','') LIKE ? LIMIT ?", (f"%{kw_py_nospace}%", limit)).fetchall())
        if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
    # 5: Pinyin initials — uses idx_products_initials
    kw_init = _cached_pinyin_initials(kw)
    if kw_init:
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE initials LIKE ? LIMIT ?", (f"%{kw_init}%", limit)).fetchall())
        if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
    # 6: Category (case-insensitive) — uses idx_products_category
    r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category=? COLLATE NOCASE LIMIT ?", (kw, limit)).fetchall())
    if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
    # 7: AI fuzzy via jieba
    seen, combined = set(), []
    for token in jieba.lcut(kw):
        token = token.strip()
        if len(token) < 2: continue
        for col in ("name", "spec", "description"):
            for rr in db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE {col} LIKE ? LIMIT ?", (f"%{token}%", limit)).fetchall():
                if rr["id"] not in seen:
                    seen.add(rr["id"])
                    combined.append(dict(rr))
            if len(combined) >= limit:
                ranked = _rank_results(combined[:limit], kw)
                _search_cache.put(ck, ranked)
                return ranked
    ranked = _rank_results(combined[:limit], kw)
    _search_cache.put(ck, ranked)
    return ranked

def _intent_search(keyword: str, limit: int) -> list[dict[str, Any]]:
    for pattern in INTENT_MAP:
        if pattern in keyword:
            seen, combined = set(), []
            for q in [keyword] + INTENT_MAP[pattern]:
                for r in _search_single(q, limit):
                    if r["id"] not in seen:
                        seen.add(r["id"])
                        r["_source"] = f"intent:{pattern}" if q != keyword else "direct"
                        combined.append(r)
                if len(combined) >= limit * 3: break
            return combined[:limit]
    return _search_single(keyword, limit)

# ─── "不能说没有" Helper Functions ─────────────────────────────────────────────

def _expand_search(kw: str) -> list[str]:
    """搜索同义词扩展：先用SYNONYM_MAP(标准→相关), 再用SYNONYM_EXPANSIONS(口语→标准)。"""
    kw_lower = kw.lower()
    expanded = set()
    # 精确匹配（标准→相关）
    if kw in SYNONYM_MAP:
        expanded.update(SYNONYM_MAP[kw])
    # 子串匹配
    for key, synonyms in SYNONYM_MAP.items():
        if kw in key or key in kw:
            expanded.update(synonyms)
            expanded.add(key)
    # 口语→标准扩展
    colloq = _expand_colloquial(kw)
    expanded.update(colloq)
    expanded.discard(kw)
    return list(expanded)

def _infer_category(kw: str) -> str | None:
    """从搜索词推断所属类别。返回最匹配的类别名，或None。"""
    for category, keywords in CATEGORY_KEYWORDS.items():
        for cat_kw in keywords:
            if cat_kw in kw or kw in cat_kw:
                return category
    return None

def _get_hot_products_by_category(category: str, limit: int = 5) -> list[dict]:
    """获取某类别下的热门商品（按库存量降序，表示流转快的商品）。"""
    db = get_db()
    return _rows(db.execute(
        f"SELECT {_SEARCH_COLS} FROM products WHERE category LIKE ? ORDER BY stock_qty DESC LIMIT ?",
        (f"%{category}%", limit)
    ).fetchall())

def _get_hot_products(limit: int = 5) -> list[dict]:
    """获取全店热门商品（按库存量降序）。"""
    db = get_db()
    return _rows(db.execute(
        f"SELECT {_SEARCH_COLS} FROM products ORDER BY stock_qty DESC LIMIT ?",
        (limit,)
    ).fetchall())

def _get_cross_sell_for(product: dict) -> list:
    """Look up cross-sell items from CROSS_SELL map, fallback to same-category products."""
    db = get_db()
    name = product.get("name", "")
    category = product.get("category", "")
    for key, items in CROSS_SELL.items():
        if key in name or key in category:
            result = []
            for rn in items:
                result.extend(_rows(db.execute(
                    f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 2", (f"%{rn}%",)
                ).fetchall()))
            return result
    items = _rows(db.execute(
        f"SELECT {_SEARCH_COLS} FROM products WHERE category=? AND id!=? LIMIT 3",
        (category, product["id"])
    ).fetchall())
    return items

def _format_location(loc: str) -> str:
    """Convert 'A-3-2-5' to 'A区-3排-2层-第5格'."""
    if not loc:
        return "请咨询店员"
    parts = loc.split("-")
    if len(parts) == 4:
        return f"{parts[0]}区-{parts[1]}排-{parts[2]}层-第{parts[3]}格"
    return loc

def _explain_alternative(query: str, alternative: dict) -> str:
    """Generate human explanation of why this alternative works."""
    alt_name = alternative.get("name", "")
    alt_spec = alternative.get("spec", "")
    reason = f"「{alt_name}」"
    if alt_spec:
        reason += f"（{alt_spec}）"
    reason += "可以替代使用，功能相近"
    return reason

# ─── 20 MCP Tools ────────────────────────────────────────────────────────────

@mcp.tool(description="Main product search with synonym expansion, intent mapping, and 7-layer degradation chain")
def search_products(keyword: str, limit: int = 10) -> dict:
    try:
        if not keyword or not keyword.strip(): return _ok([])
        kw = keyword.strip()
        corrected_kw, correction_hint = _correct_search_query(kw)
        expanded_terms = _expand_search(corrected_kw)
        if corrected_kw != kw and corrected_kw not in expanded_terms:
            expanded_terms.insert(0, corrected_kw)
        seen = set()
        combined = []
        deadline = time.time() + SEARCH_TIMEOUT_SECONDS

        for term in expanded_terms:
            if time.time() > deadline:
                break
            for r in _intent_search(term, limit):
                if r["id"] not in seen:
                    seen.add(r["id"])
                    r["_search_term"] = term
                    combined.append(r)
            if len(combined) >= limit:
                break

        return _ok(combined[:limit], total=len(combined[:limit]), keyword=kw, corrected_keyword=corrected_kw, correction_hint=correction_hint, expanded_terms=expanded_terms)
    except Exception as e: return _err(str(e))

@mcp.tool(description="不能说没有：7层降级搜索，永不拒客。店有→替代→语义→同义词→分类→热门→调货")
def never_say_no(keyword: str, limit: int = 5) -> dict:
    try:
        db = get_db()
        raw_kw = _normalize_keyword(keyword)
        kw, correction_hint = _correct_search_query(raw_kw)
        deadline = time.time() + SEARCH_TIMEOUT_SECONDS

        # Layer 1: Exact match (name or barcode) — uses indexes
        exact = _rows(db.execute(
            f"SELECT {_SEARCH_COLS} FROM products WHERE name=? COLLATE NOCASE LIMIT ?",
            (kw, limit)
        ).fetchall())
        if not exact:
            exact = _rows(db.execute(
                f"SELECT {_SEARCH_COLS} FROM products WHERE barcode=? COLLATE NOCASE LIMIT ?",
                (kw, limit)
            ).fetchall())

        if exact:
            product = exact[0]
            cross_sell = _get_cross_sell_for(product)
            result = {
                "layer": 1,
                "level": "店有现货 ✅",
                "message": "店里就有，不用愁！",
                "products": exact,
                "cross_sell": cross_sell,
                "location_tip": f"在{_format_location(product.get('location',''))}",
                "correction_hint": correction_hint,
            }
            return _ok(result)

        # Layer 2: Similar/alternative via LIKE search — split OR for index usage
        similar = _rows(db.execute(
            f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT ?",
            (f"%{kw}%", limit)
        ).fetchall())
        if not similar:
            similar = _rows(db.execute(
                f"SELECT {_SEARCH_COLS} FROM products WHERE spec LIKE ? LIMIT ?",
                (f"%{kw}%", limit)
            ).fetchall())
        if not similar:
            similar = _rows(db.execute(
                f"SELECT {_SEARCH_COLS} FROM products WHERE description LIKE ? LIMIT ?",
                (f"%{kw}%", limit)
            ).fetchall())

        if similar:
            result = {
                "layer": 2,
                "level": "推荐替代品 🔄",
                "message": "这款暂时没货，但给您推荐类似的：",
                "products": similar,
                "reason": _explain_alternative(kw, similar[0]),
                "note": "规格功能相近，完全可以用",
                "correction_hint": correction_hint,
            }
            return _ok(result)

        # Layer 3: FTS5 + Vector semantic search (RRF fusion) — skip if near deadline
        if time.time() < deadline:
            fts_results = []
            try:
                pcols = ",".join(f"p.{c}" for c in _SEARCH_COLS.split(","))
                fts_results = _rows(db.execute(
                    f"SELECT {pcols} FROM products p JOIN products_fts f ON p.id=f.rowid WHERE products_fts MATCH ? ORDER BY rank LIMIT ?",
                    (" OR ".join(kw.split()), limit)
                ).fetchall())
            except Exception:
                pass
            vec_timeout = max(0.5, deadline - time.time())
            vec_results = _vector_search_with_timeout(kw, limit, timeout=vec_timeout)
            if fts_results or vec_results:
                fused = _rrf_fuse(fts_results, vec_results, limit)
                result = {
                    "layer": 3,
                    "level": "语义匹配",
                    "message": "没找到完全匹配的，但语义相近的有这些：",
                    "products": fused,
                    "reason": "基于语义相似度推荐",
                    "note": "功能相近，可以满足您的需求",
                    "correction_hint": correction_hint,
                }
                return _ok(result)

        # Layer 4: Synonym expansion search — skip if near deadline
        if time.time() < deadline:
            synonyms = _expand_search(kw)
            if synonyms:
                seen, syn_results = set(), []
                for syn in synonyms[:10]:  # 最多扩展10个同义词
                    for r in _search_single(syn, limit):
                        if r["id"] not in seen:
                            seen.add(r["id"])
                            r["_source"] = f"synonym:{syn}"
                            syn_results.append(r)
                    if len(syn_results) >= limit:
                        break
                if syn_results:
                    result = {
                        "layer": 4,
                        "level": "同义词匹配",
                        "message": f"「{kw}」没找到，但同类型产品有：",
                        "products": syn_results[:limit],
                        "reason": f"根据同义词「{'、'.join(synonyms[:5])}」匹配",
                        "note": "这些是同类产品，功能相近",
                        "correction_hint": correction_hint,
                    }
                    return _ok(result)

        # Layer 5: Category recommendation（分类推荐）
        category = _infer_category(kw)
        if category:
            cat_products = _get_hot_products_by_category(category, limit)
            if cat_products:
                result = {
                    "layer": 5,
                    "level": "分类推荐 📂",
                    "message": f"「{kw}」没找到，但{category}热门产品有：",
                    "products": cat_products,
                    "reason": f"根据「{kw}」推断属于{category}",
                    "note": f"以下是{category}中热销的商品",
                    "correction_hint": correction_hint,
                }
                return _ok(result)

        # Layer 6: Hot products（热门商品推荐）
        hot_products = _get_hot_products(limit)
        if hot_products:
            result = {
                "layer": 6,
                "level": "热门推荐 🔥",
                "message": f"「{kw}」暂时没有，看看店里热销的商品：",
                "products": hot_products,
                "reason": "全店热销商品推荐",
                "note": "这些都是客户常买的好货",
                "correction_hint": correction_hint,
            }
            return _ok(result)

        # Layer 7: No match at all - transfer prediction
        result = {
            "layer": 7,
            "level": "可调货 📦",
            "message": "可以调到货！",
            "products": [],
            "correction_hint": correction_hint,
            "transfer_info": {
                "estimated_days": "2-5天",
                "action": "麻烦留下联系方式，到货通知您",
                "note": f"您说的「{keyword}」我们常规不备货，但可以从总仓调过来"
            }
        }
        return _ok(result)
    except Exception as e:
        return _err(str(e))

@mcp.tool(description="Exact product lookup by barcode (falls back to LIKE for partial match)")
def query_product(barcode: str) -> dict:
    try:
        db = get_db()
        kw = barcode.strip()
        r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode=? COLLATE NOCASE", (kw,)).fetchone()
        if not r:
            r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode LIKE ? LIMIT 1", (f"%{kw}%",)).fetchone()
        return _ok(dict(r)) if r else _err_not_found(f"未找到条码 {barcode}")
    except Exception as e: return _err(str(e))

@mcp.tool(description="Check stock availability with alternative suggestions")
def check_stock(name: str, spec: str = "", qty: int = 1) -> dict:
    try:
        db = get_db()
        rows = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? AND (spec LIKE ? OR ?='')", (f"%{name}%", f"%{spec}%", spec)).fetchall()
        if not rows: return _err_not_found(f"未找到产品 {name}")
        results = [{**dict(r), "enough": r["stock_qty"] >= qty} for r in rows]
        alts = []
        if results and not results[0]["enough"]:
            alts = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category=(SELECT category FROM products WHERE id=?) AND id!=? LIMIT 3", (results[0]["id"], results[0]["id"])).fetchall())
        return _ok(results, alternatives=alts)
    except Exception as e: return _err(str(e))

@mcp.tool(description="Calculate price quote for a product")
def calculate_price(name: str, spec: str, qty: int = 1) -> dict:
    try:
        # 使用完整搜索管道（纠错→同义词扩展→意图搜索→多层降级）
        corrected_kw, _ = _correct_search_query(name)
        expanded_terms = _expand_search(corrected_kw or name)
        all_terms = [name]
        if corrected_kw and corrected_kw != name:
            all_terms.append(corrected_kw)
        all_terms.extend(t for t in expanded_terms if t not in all_terms)
        if spec:
            all_terms.append(f"{name} {spec}")
            all_terms.append(spec)
        seen_ids = set()
        results = []
        for term in all_terms:
            for r in _intent_search(term, 5):
                if r["id"] not in seen_ids:
                    seen_ids.add(r["id"])
                    results.append(r)
            if len(results) >= 3:
                break
        if not results:
            return _err_not_found(f"未找到产品 {name} {spec}")
        r = results[0]
        return _ok({"product": r["name"], "spec": r["spec"], "unit": r["unit"], "unit_price": r["sell_price"],
            "qty": qty, "subtotal": round(r["sell_price"] * qty, 2), "cost_total": round(r["cost_price"] * qty, 2) if r["cost_price"] else None})
    except Exception as e: return _err(str(e))

@mcp.tool(description="Determine which category a keyword belongs to")
def classify_category(keyword: str) -> dict:
    try:
        db = get_db(); kw = keyword.strip()
        r = db.execute("SELECT DISTINCT category FROM products WHERE category LIKE ?", (f"%{kw}%",)).fetchall()
        if r: return _ok([x["category"] for x in r])
        r = db.execute("SELECT DISTINCT category FROM products WHERE name LIKE ? LIMIT 5", (f"%{kw}%",)).fetchall()
        if r: return _ok(list(set(x["category"] for x in r)))
        return _ok([], error=None)
    except Exception as e: return _err(str(e))

@mcp.tool(description="Find substitute or alternative products in same category")
def get_alternative(name: str, spec: str = "") -> dict:
    try:
        db = get_db()
        r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? AND (spec LIKE ? OR ?='')", (f"%{name}%", f"%{spec}%", spec)).fetchone()
        if not r: return _err_not_found(f"未找到产品 {name}")
        alts = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category=? AND id!=? ORDER BY sell_price ASC LIMIT 5", (r["category"], r["id"])).fetchall())
        return _ok(alts, original=dict(r))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Look up specification aliases (e.g. 4分->DN15)")
def get_spec_synonyms(spec: str) -> dict:
    try:
        s = spec.strip(); result = {}
        if s in SPEC_ALIASES: result = {"standard": SPEC_ALIASES[s], "colloquial": s}
        for k, v in SPEC_ALIASES.items():
            if v == s: result = {"standard": v, "colloquial": k}; break
        return _ok(result if result else {"original": s, "synonyms": []})
    except Exception as e: return _err(str(e))

@mcp.tool(description="List products below stock threshold")
def low_stock_alert(threshold: int = 10) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE stock_qty < ? ORDER BY stock_qty ASC", (threshold,)).fetchall()
        return _ok(_rows(r), total=len(r), threshold=threshold)
    except Exception as e: return _err(str(e))

@mcp.tool(description="List all products in a category")
def get_category_products(category: str, limit: int = 20) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category LIKE ? LIMIT ?", (f"%{category}%", limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Search product by product name with synonym expansion and fuzzy matching")
def get_product_by_name(name: str) -> dict:
    try:
        results = _search_single(name, 20)
        return _ok(results, total=len(results))
    except Exception as e: return _err(str(e))

@mcp.tool(description="List all products by brand")
def get_brand_products(brand: str, limit: int = 20) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE brand LIKE ? LIMIT ?", (f"%{brand}%", limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Search products within a price range")
def get_price_range(min_price: float, max_price: float, limit: int = 20) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE sell_price>=? AND sell_price<=? ORDER BY sell_price ASC LIMIT ?", (min_price, max_price, limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Get stock summary statistics by warehouse")
def get_stock_summary(warehouse: str = "") -> dict:
    try:
        db = get_db()
        q = "SELECT warehouse, COUNT(*) as product_count, SUM(stock_qty) as total_stock, SUM(sell_price*stock_qty) as total_value FROM products"
        params = ()
        if warehouse: q += " WHERE warehouse LIKE ?"; params = (f"%{warehouse}%",)
        else: q += " GROUP BY warehouse"
        return _ok(_rows(db.execute(q, params).fetchall()))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Get cross-sell recommendations using knowledge base rules")
def get_cross_sell(name: str, spec: str = "") -> dict:
    try:
        db = get_db()
        mk = next((k for k in CROSS_SELL if k in name), None)
        if not mk: return _ok([], message="无关联销售推荐")
        recs = []
        for rn in CROSS_SELL[mk]:
            recs.extend(_rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 2", (f"%{rn}%",)).fetchall()))
        return _ok(recs, rule=mk)
    except Exception as e: return _err(str(e))

@mcp.tool(description="Explain what a specification means in plain language")
def explain_spec(spec: str) -> dict:
    try:
        ss = spec.strip(); ex = []
        for k, v in SPEC_ALIASES.items():
            if k in ss: ex.append(f"{k} 相当于 {v}")
            if v in ss and v not in ("304", "430"): ex.append(f"{v} 俗称 {k}")
        m = re.search(r"DN(\d+)", ss)
        if m: ex.append(f"DN{m.group(1)} 表示公称直径约 {m.group(1)}mm")
        m = re.search(r"(\d+(?:\.\d+)?)mm²", ss)
        if m: ex.append(f"{m.group(1)}mm² 表示导体截面积")
        if not ex: ex.append(f"规格 '{ss}' 为标准工业规格")
        return _ok({"spec": ss, "explanations": ex})
    except Exception as e: return _err(str(e))

@mcp.tool(description="Return installation tips from knowledge base")
def get_installation_tips(product_name: str) -> dict:
    try:
        for k, v in INSTALL_TIPS.items():
            if k in product_name: return _ok({"product": product_name, "tips": v})
        r = get_db().execute("SELECT name, category FROM products WHERE name LIKE ? LIMIT 1", (f"%{product_name}%",)).fetchall()
        if r: return _ok({"product": product_name, "tips": f"这是{r[0]['category']}类产品。安装请参考产品说明书，确保使用正确工具和防护措施。"})
        return _ok({"product": product_name, "tips": "请参考产品说明书进行安装。"})
    except Exception as e: return _err(str(e))

@mcp.tool(description="Calculate price for multiple items")
def batch_price(items: list) -> dict:
    try:
        results = []; gt = 0.0
        for item in items:
            name = item.get("name", ""); spec = item.get("spec", ""); qty = item.get("qty", 1)
            # 使用完整搜索管道（纠错→同义词扩展→意图搜索→多层降级）
            corrected_kw, _ = _correct_search_query(name)
            expanded_terms = _expand_search(corrected_kw or name)
            all_terms = [name]
            if corrected_kw and corrected_kw != name:
                all_terms.append(corrected_kw)
            all_terms.extend(t for t in expanded_terms if t not in all_terms)
            if spec:
                all_terms.append(f"{name} {spec}")
            seen_ids = set()
            rows_list = []
            for term in all_terms:
                for r in _intent_search(term, 5):
                    if r["id"] not in seen_ids:
                        seen_ids.add(r["id"])
                        rows_list.append(r)
                if len(rows_list) >= 3:
                    break
            row = rows_list[0] if rows_list else None
            if row:
                st = round(row["sell_price"] * qty, 2); gt += st
                results.append({"name": row["name"], "spec": row["spec"], "unit_price": row["sell_price"], "qty": qty, "subtotal": st, "found": True})
            else:
                results.append({"name": name, "spec": spec, "qty": qty, "found": False, "error": "未找到该产品"})
        return _ok({"items": results, "grand_total": round(gt, 2), "item_count": len(results)})
    except Exception as e: return _err(str(e))

@mcp.tool(description="Format a complete price quote for printing")
def format_quote(items: list) -> dict:
    try:
        db = get_db(); lines = []; total = 0.0; i = 1
        qt = "=" * 40 + "\n     老王五金店 - 报价单\n" + "=" * 40 + "\n\n"
        for item in items:
            nm = item.get("name", ""); sp = item.get("spec", ""); qty = item.get("qty", 1); pr = item.get("unit_price")
            if pr is None:
                corrected_kw, _ = _correct_search_query(nm)
                expanded = _expand_search(corrected_kw or nm)
                all_terms = [nm]
                if corrected_kw and corrected_kw != nm: all_terms.append(corrected_kw)
                all_terms.extend(t for t in expanded if t not in all_terms)
                found_r = None
                for term in all_terms:
                    rows = _intent_search(term, 1)
                    if rows: found_r = rows[0]; break
                r = found_r
                pr = r["sell_price"] if r else 0; unit = r["unit"] if r else "个"
            else:
                rows = _search_single(nm, 1)
                r = rows[0] if rows else None
                unit = r["unit"] if r else item.get("unit", "个")
            st = round(pr * qty, 2); total += st
            ln = f"{i:2d}. {nm} {sp}  x{qty}{unit}  ¥{pr:.2f}  = ¥{st:.2f}"
            qt += ln + "\n"; lines.append(ln); i += 1
        qt += "\n" + "-" * 40 + f"\n    合计: ¥{total:.2f}\n" + "=" * 40 + "\n"
        return _ok({"quote_text": qt, "lines": lines, "total": round(total, 2), "item_count": len(lines)})
    except Exception as e: return _err(str(e))

@mcp.tool(description="Find nearby products in same category with similar name")
def get_nearby_products(category: str, name: str, limit: int = 5) -> dict:
    try:
        db = get_db()
        r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category LIKE ? AND name LIKE ? ORDER BY name LIMIT ?", (f"%{category}%", f"%{name}%", limit)).fetchall()
        if not r:
            r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category LIKE ? LIMIT ?", (f"%{category}%", limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Return server health status (db_size, record_count, uptime, vector_search)")
def health_check() -> dict:
    try:
        db = get_db()
        cnt = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        db_sz = os.path.getsize(DB_PATH); up = int(time.time() - START_TIME)
        h, m, s = up // 3600, (up % 3600) // 60, up % 60
        vec_count = 0
        vec_enabled = False
        if _HAVE_SQLITE_VEC:
            try:
                vec_count = db.execute("SELECT COUNT(*) FROM products_vec").fetchone()[0]
                vec_enabled = vec_count > 0
            except Exception:
                pass
        return _ok({"status": "healthy", "uptime": f"{h}h {m}m {s}s", "uptime_seconds": up,
            "db_size_bytes": db_sz, "db_size_kb": round(db_sz / 1024, 1), "record_count": cnt, "tools_count": 33,
            "requests_total": _request_count, "errors_total": _error_count,
            "vector_search": vec_enabled, "vector_indexed": vec_count, "embedding_model": "BAAI/bge-small-zh-v1.5",
            "never_say_no": True, "search_cache": _search_cache.stats()})
    except Exception as e: return _err(str(e))

# ─── 3 New Tools: Location Management ────────────────────────────────────────────

@mcp.tool(description="Update product storage location (format: A-1-2-3 = zone-shelf-level-bin)")
def update_location(barcode: str, location: str) -> dict:
    try:
        db = get_db()
        r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode=? COLLATE NOCASE", (barcode.strip(),)).fetchone()
        if not r:
            r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode LIKE ? LIMIT 1", (f"%{barcode.strip()}%",)).fetchone()
        if not r:
            return _err_not_found(f"未找到条码 {barcode}")
        db.execute("UPDATE products SET location=? WHERE id=?", (location.strip(), r["id"]))
        db.commit()
        updated = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE id=?", (r["id"],)).fetchone()
        return _ok(dict(updated))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Get product location in store by keyword search")
def get_product_location(keyword: str) -> dict:
    try:
        results = _search_single(keyword, 5)
        if not results:
            return _err_not_found(f"未找到产品: {keyword}")
        for r in results:
            loc = r.get("location") or "未设置"
            parts = loc.split("-") if loc != "未设置" else []
            if len(parts) == 4:
                r["location_display"] = f"{parts[0]}区-{parts[1]}排-{parts[2]}层-第{parts[3]}格"
            else:
                r["location_display"] = loc
        return _ok(results, total=len(results))
    except Exception as e: return _err(str(e))

@mcp.tool(description="Find nearby products in same location area (e.g. 'A-1' for Zone A Rack 1)")
def nearby_stock(location_prefix: str) -> dict:
    try:
        prefix = location_prefix.strip()
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE location LIKE ? ORDER BY location", (f"{prefix}%",)).fetchall()
        return _ok(_rows(r), total=len(r), prefix=prefix)
    except Exception as e: return _err(str(e))

# ─── 2 New Tools: Vector Search ─────────────────────────────────────────────────

@mcp.tool(description="Natural language semantic search (e.g., '需要固定东西到墙上' finds expansion bolts)")
def semantic_search(keyword: str, limit: int = 10) -> dict:
    try:
        kw = keyword.strip()
        if not kw:
            return _ok([])
        results = _vector_search(kw, limit)
        return _ok(results, total=len(results), keyword=kw, search_type="vector")
    except Exception as e:
        return _err(str(e))

@mcp.tool(description="""Search products by image description. Agent should FIRST use MiMo v2.5 multimodal model to understand the image,
then extract product name/spec/features into a text description, then call this tool for structured search.
Args:
    image_description: MiMo-recognized image content description, including product name, spec, features etc.
    limit: Maximum number of results to return (default 5)
""")
def search_by_image(image_description: str, limit: int = 5) -> dict:
    """通过图片描述搜索商品。Agent收到用户发来的图片后，先用MiMo多模态模型理解图片内容，
    提取商品名称/规格/特征，然后调用此工具进行结构化搜索。"""
    try:
        # Image descriptions from MiMo are NL, so jieba + vector search are most effective

        import jieba
        words = [w for w in jieba.lcut(image_description) if len(w) >= 2 and w.strip()]

        seen = set()
        results = []
        for word in words:
            for r in _search_single(word, limit):
                if r["id"] not in seen:
                    seen.add(r["id"])
                    r["_matched_by"] = word
                    results.append(r)
            if len(results) >= limit:
                break

        if not results:
            results = _vector_search(image_description, limit)

        if not results:
            results = _intent_search(image_description, limit)

        if results:
            return _ok({
                "source": "image_search",
                "description_analyzed": image_description,
                "keywords_extracted": words[:10],
                "results": results[:limit],
                "total_found": len(results),
                "note": "根据图片描述匹配的商品"
            })

        return _ok({
            "source": "image_search",
            "description_analyzed": image_description,
            "keywords_extracted": words[:10],
            "results": [],
            "total_found": 0,
            "note": "未找到匹配商品，建议联系店员确认"
        })
    except Exception as e:
        return _err(str(e))

@mcp.tool(description="Report vector search index status (indexed count, model info)")
def search_status() -> dict:
    try:
        db = get_db()
        total = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        indexed = 0
        if _HAVE_SQLITE_VEC:
            try:
                indexed = db.execute("SELECT COUNT(*) FROM products_vec").fetchone()[0]
            except Exception:
                pass
        return _ok({
            "total_products": total,
            "indexed_vectors": indexed,
            "embedding_model": "BAAI/bge-small-zh-v1.5",
            "vector_dim": 512,
            "hybrid_search_enabled": _HAVE_SQLITE_VEC and _HAVE_FASTEMBED,
        })
    except Exception as e:
        return _err(str(e))

# ─── 5 New Tools: Knowledge Base & Scenario Matching ──────────────────────────────

@mcp.tool(description="Search hardware knowledge base for installation guides, usage tips, FAQs")
def search_knowledge(query: str, limit: int = 5) -> dict:
    """Search the hardware knowledge base. Covers installation guides, product usage tips,
    material properties, common problems, and solutions."""
    try:
        db = get_db()
        results = []
        # Use combined LIKE + FTS5 search for best Chinese support
        like_q = f"%{query}%"
        try:
            fts_results = db.execute(
                "SELECT question, answer, category, keyword FROM knowledge_base_fts WHERE knowledge_base_fts MATCH ? ORDER BY rank LIMIT ?",
                (query, limit)
            ).fetchall()
            for r in fts_results:
                results.append({"question": r[0], "answer": r[1], "category": r[2], "keyword": r[3]})
        except Exception:
            pass
        # Fallback: LIKE search on question and answer
        if len(results) < limit:
            like_results = db.execute(
                "SELECT question, answer, category, keyword FROM knowledge_base WHERE question LIKE ? OR answer LIKE ? OR keyword LIKE ? LIMIT ?",
                (like_q, like_q, like_q, limit)
            ).fetchall()
            seen = {r["question"] for r in results}
            for r in like_results:
                if r[0] not in seen and len(results) < limit:
                    results.append({"question": r[0], "answer": r[1], "category": r[2], "keyword": r[3]})
                    seen.add(r[0])
        return _ok(results, total=len(results))
    except Exception as e:
        return _err(str(e))

@mcp.tool(description="Match a user query to known hardware store scenarios (e.g., '换水龙头', '装修厨房')")
def match_scenario(query: str) -> dict:
    """Identify which hardware scenario the user is describing.
    Returns scenario details including required products, tools, and steps."""
    try:
        db = get_db()
        results = []
        rows = db.execute(
            "SELECT id, name, keywords_json, products_json, category, priority, hint FROM intent_scenarios"
        ).fetchall()
        q_lower = query.lower()
        for r in rows:
            keywords = _json.loads(r["keywords_json"] or "[]")
            name = r["name"] or ""
            score = 0
            for kw in keywords:
                if kw in query:
                    score += 10
            if name and name.replace(" ", "") in query.replace(" ", ""):
                score += 5
            if score > 0:
                results.append({
                    "id": r["id"],
                    "name": name,
                    "category": r["category"],
                    "priority": r["priority"],
                    "hint": r["hint"],
                    "products": _json.loads(r["products_json"] or "[]"),
                    "matchScore": score,
                })
        results.sort(key=lambda x: -x["matchScore"])
        return _ok(results[:5], total=len(results))
    except Exception as e:
        return _err(str(e))

# ─── Long-Term Memory System ─────────────────────────────────────────

@mcp.tool(description="Store a memory with key-value pair for long-term recall across sessions")
def store_memory(key: str, value: str, context: str = "") -> dict:
    """Remember something across sessions. Use unique keys like 'customer_张老板', 'order_20260620_水管'."""
    try:
        db = get_db()
        db.execute("""
            INSERT OR REPLACE INTO memories (key, value, context, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        """, (key.strip(), value.strip(), context.strip()))
        db.commit()
        return _ok({"key": key, "stored": True})
    except Exception as e:
        return _err(str(e))

@mcp.tool(description="Recall memories by key (supports partial match with % wildcard)")
def recall_memory(key: str) -> dict:
    """Recall memories matching a key pattern. Use % for wildcard (e.g. 'customer_张%' finds all entries for 张老板)."""
    try:
        db = get_db()
        pattern = key.strip()
        if "%" not in pattern:
            pattern = pattern
        rows = db.execute(
            "SELECT * FROM memories WHERE key LIKE ? ORDER BY updated_at DESC",
            (pattern,)
        ).fetchall()
        return _ok([dict(r) for r in rows], total=len(rows))
    except Exception as e:
        return _err(str(e))

@mcp.tool(description="Delete a specific memory by exact key")
def forget_memory(key: str) -> dict:
    """Permanently remove a memory by its exact key."""
    try:
        db = get_db()
        db.execute("DELETE FROM memories WHERE key = ?", (key.strip(),))
        db.commit()
        return _ok({"deleted": True, "key": key})
    except Exception as e:
        return _err(str(e))

@mcp.tool(description="List all memories with optional pattern filtering (searches key and value)")
def list_memories(pattern: str = "") -> dict:
    """List stored memories. If pattern is empty, returns latest 50. Pattern searches both key and value."""
    try:
        db = get_db()
        if pattern:
            p = f"%{pattern.strip()}%"
            rows = db.execute(
                "SELECT key, value, context, updated_at FROM memories WHERE key LIKE ? OR value LIKE ? ORDER BY updated_at DESC LIMIT 50",
                (p, p)
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT key, value, context, updated_at FROM memories ORDER BY updated_at DESC LIMIT 50"
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            if d["value"] and len(d["value"]) > 200:
                d["value"] = d["value"][:200]
            results.append(d)
        return _ok(results, total=len(results))
    except Exception as e:
        return _err(str(e))

def main():
    _setup_logging()
    print("老王3.0 MCP Server 启动中...\n  初始化数据库...", file=sys.stderr)
    db_warmup()
    print("老王3.0 MCP Server ready — 五金店助手已启动", file=sys.stderr)
    logging.info("MCP Server started on :8766 with 33 tools")
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8766)

def _setup_logging():
    log_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, "laowang3-mcp.log")
    handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=10*1024*1024, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)

if __name__ == "__main__":
    main()
