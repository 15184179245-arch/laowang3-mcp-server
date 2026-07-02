"""老王3.0 MCP Server — 34 tools, 7-layer search, intent expansion, streamable-http on :18766."""
import sqlite3, time, os, re, sys, threading, logging.handlers
from typing import Any
import inspect
from collections import OrderedDict
from functools import lru_cache
from fastmcp import FastMCP
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools.base import ToolResult
from mcp.types import TextContent
import json as _json
import jieba, pypinyin
import hashlib
from starlette.applications import Starlette
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
# jieba custom dictionary for hardware terms (prevent mis-splitting)
for _w in ("生料带", "灯带头", "灯头", "防水胶布", "大卷", "燕尾螺丝", "燕尾钉",
           "热水管", "气管快速接头", "冲击钻头", "护套线", "插线板",
           "漏电保护器", "断路器", "轨道插座", "脚手架", "木螺丝",
           "电池", "投光灯", "平板灯", "筒灯", "射灯", "吸顶灯",
           "空开", "漏保", "时控开关", "声控开关", "触摸开关",
           "网线", "电话线", "电线BV", "电缆线"):
    jieba.add_word(_w, freq=200, tag="n")

# Vector search was removed — too unreliable for hardware domain. Kept DB table, not used.

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "wujin.db")
APP_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "laowang_app.db")

# ─── Search Timeout ───────────────────────────────────────────────────────────

SEARCH_TIMEOUT_SECONDS = 5.0

# ─── LLM Query Rewrite ──────────────────────────────────────────────────────────
LLM_API_URL = "https://api.siliconflow.cn/v1/chat/completions"
LLM_API_KEY = "sk-naxovegktcserogeosvtoqghvxccysgmcjheihewhilvalmh"
LLM_MODEL = "deepseek-ai/DeepSeek-V4-Flash"
LLM_FALLBACK_MODEL = "Qwen/Qwen3-VL-30B-A3B-Instruct"
LLM_TIMEOUT = 25.0
_LLM_REWRITE_CACHE: dict[str, dict] = {}
_LLM_REWRITE_CACHE_MAX = 1000
_LLM_REWRITE_LOCK = threading.Lock()
_LLM_REWRITE_INFLIGHT: set = set()

_REWRITE_PROMPT = '用户说:"{}\"\n五金仓库有11655种商品。输出JSON:\n1. rewrite:口语转≤3个标准搜索词数组\n2. verdict:"has"或"none"\n仅输出JSON。示例:{{"rewrite":["角阀","三角阀"],"verdict":"has"}}'
_REWRITE_FALLBACK_PROMPT = '用户说:"{}"\n五金仓库有11655种商品。输出JSON:\n1. rewrite:口语转≤3个标准搜索词\n2. verdict:"has"或"none"\n仅输出JSON，不要多余文字。'

def _llm_rewrite_call(model: str, prompt: str) -> dict | None:
    try:
        import urllib.request as _ur
        body = _json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.1, "max_tokens": 128}).encode()
        req = _ur.Request(LLM_API_URL, data=body, headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_API_KEY}"})
        resp = _ur.urlopen(req, timeout=LLM_TIMEOUT)
        text = _json.loads(resp.read())["choices"][0]["message"]["content"]
        m = re.search(r'\{.*"rewrite".*"verdict".*\}', text, re.DOTALL)
        if m:
            data = _json.loads(m.group())
            return {"rewrite": data.get("rewrite", []), "verdict": str(data.get("verdict", "unknown"))}
    except Exception:
        pass
    return None

def _llm_rewrite(keyword: str) -> dict:
    if not keyword or not keyword.strip():
        return {"rewrite": [keyword], "verdict": "unknown"}
    if not LLM_API_KEY:
        return {"rewrite": [keyword], "verdict": "unknown"}
    with _LLM_REWRITE_LOCK:
        if keyword in _LLM_REWRITE_CACHE:
            return _LLM_REWRITE_CACHE[keyword]
    if keyword in _LLM_REWRITE_INFLIGHT:
        return {"rewrite": [keyword], "verdict": "unknown"}
    _LLM_REWRITE_INFLIGHT.add(keyword)
    try:
        result = _llm_rewrite_call(LLM_MODEL, _REWRITE_PROMPT.format(keyword))
        if result is None:
            result = _llm_rewrite_call(LLM_FALLBACK_MODEL, _REWRITE_FALLBACK_PROMPT.format(keyword))
        if result and result.get("rewrite"):
            if isinstance(result["rewrite"], str):
                result["rewrite"] = [result["rewrite"]]
            elif not isinstance(result["rewrite"], list):
                result["rewrite"] = [str(result["rewrite"])]
            with _LLM_REWRITE_LOCK:
                if len(_LLM_REWRITE_CACHE) < _LLM_REWRITE_CACHE_MAX:
                    _LLM_REWRITE_CACHE[keyword] = result
            return result
    except Exception:
        pass
    finally:
        _LLM_REWRITE_INFLIGHT.discard(keyword)
    return {"rewrite": [keyword], "verdict": "unknown"}

_COMMON_TERMS = [
    "水管", "电线", "开关", "插座", "角阀", "三角阀", "球阀", "水龙头",
    "灯", "灯泡", "LED", "螺丝", "钉子", "胶带", "生料带", " PVC管",
    "管接头", "三通", "弯头", "直接", "大小头", "堵头", "管卡",
    "电线BV", "护套线", "网线", "电话线", "电缆", "配电箱", "空开",
    "漏电保护", "断路器", "保险丝", "接触器", "继电器", "时控开关",
    "插座面板", "开关面板", "明盒", "暗盒", "86盒", "接线盒", "过线盒",
    "膨胀管", "膨胀螺丝", "自攻螺丝", "木螺丝", "螺丝刀", "扳手",
    "钳子", "锤子", "卷尺", "水平尺", "美工刀", "手套", "口罩",
    "发泡胶", "玻璃胶", "结构胶", "密封胶", "AB胶", "502胶水",
    "防水涂料", "油漆", "刷子", "滚筒", "砂纸", "铁丝", "扎带",
    "线管", "线槽", "桥架", "接地线", "双控开关", "声控开关",
    "热水器", "排气扇", "换气扇", "门锁", "合页", "拉手", "地漏",
    "角磨机", "电钻", "切割片", "砂轮", "钻头", "开孔器",
]

def _prewarm_cache():
    prewarmed = 0
    db = get_db()
    all_terms = list(dict.fromkeys(list(_COMMON_TERMS) + list(SYNONYM_EXPANSIONS.keys())))
    for term in all_terms:
        try:
            r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 5", (f"%{term}%",)).fetchall())
            if r:
                _search_cache.put(_cache_key(term, 5), _rank_results(r, term))
                prewarmed += 1
        except Exception:
            pass
    import logging
    logger = logging.getLogger("mcp")
    logger.info(f"Cache prewarmed: {prewarmed} terms")
    logging.getLogger(__name__).info(f"Cache prewarmed: {prewarmed} terms")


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
    "电工": ["电线", "电缆", "开关", "插座", "断路器", "漏电", "配电箱", "电线管", "桥架"],
    "电焊": ["焊条", "焊丝", "焊机", "切割片", "焊帽", "焊手套", "电焊面罩"],
    "焊接": ["焊条", "焊丝", "焊机", "焊炬", "焊枪", "氧气表", "乙炔管"],
    "照明": ["LED", "灯泡", "灯管", "吸顶灯", "投光灯", "射灯", "灯带", "镇流器", "驱动器"],
    "消防": ["灭火器", "灭火器箱", "烟感报警器", "应急灯", "消防水带"],
    "安全": ["安全帽", "口罩", "防护眼镜", "反光背心", "安全绳", "劳保手套"],
    "文具": ["签字笔", "笔记本", "文件夹", "剪刀", "计算器", "订书机", "胶带"],
    "办公": ["打印纸", "订书机", "档案盒", "文件架", "白板笔"],
    "清洁": ["垃圾袋", "洗洁精", "抹布", "扫把簸箕套装", "橡胶手套", "保鲜膜"],
    "油漆": ["乳胶漆", "腻子粉", "砂纸", "滚筒刷", "油漆刷"],
    "灯具": ["灯泡", "吸顶灯", "灯管", "射灯", "灯带", "投光灯", "LED"],
    "锁具": ["门锁", "挂锁", "合页", "门吸", "抽屉锁"],
    "园艺": ["花园水管", "喷头", "园艺铲", "修枝剪", "花洒"],
    "五金": ["螺丝", "螺栓", "螺母", "垫圈", "铆钉", "铁丝", "钢钉", "门锁", "合页", "拉手"],
    "紧固件": ["螺丝", "螺栓", "螺母", "垫圈", "膨胀螺丝", "自攻螺丝", "铆钉"],
    "耗材": ["螺丝", "钻头", "绝缘胶带", "生料带", "砂纸", "玻璃胶", "胶带"],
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
               "灯头", "灯泡", "镇流器", "驱动器"],
    "焊接类": ["焊条", "焊丝", "焊机", "焊炬", "焊枪", "焊帽", "电焊面罩",
               "焊手套", "切割片", "砂轮片", "角磨片", "氧气表", "乙炔管",
               "二氧化碳表", "导电嘴", "保护咀", "送丝管"],
    "电线电缆类": ["电线", "电缆", "BV", "BVV", "RVV", "RVS", "护套线",
                   "橡套电缆", "焊把线", "电力电缆", "控制电缆"],
    "建材类": ["螺丝", "螺栓", "螺母", "垫圈", "铆钉", "铁丝", "钢钉",
                "门锁", "合页", "门吸", "拉手", "锁具", "油漆", "腻子",
                "水泥", "沙子", "砖", "瓷砖", "地板", "石膏板", "铝扣板",
                "龙骨", "防水", "密封条", "发泡胶"],
    "耗材类": ["螺丝", "钻头", "绝缘胶带", "生料带", "砂纸", "玻璃胶",
                "胶带", "双面胶", "防水胶带", "AB胶", "万能胶", "热熔胶",
                "美纹纸", "砂轮片", "磨片", "钢丝刷"],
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
    "管卡": "管箍", "管夹": "管箍", "管接头": "管箍", "管卡炮钉": "管卡钉",
    # 电气类
    "电缆线": "电线", "家用电线": "电线",
    "漏电开关": "漏电保护器", "空气开关": "断路器", "空开": "断路器", "断路器2P": "小型断路器",
    "86盒": "86暗盒", "暗盒": "86暗盒",
    "插头": "插座", "排插": "插座", "插线板": "插排|插座", "接线板": "插座",
    "电灯开关": "开关", "墙壁开关": "开关",
    # 灯具类
    "电灯泡": "灯泡", "led灯泡": "LED灯泡",
    "日光灯": "灯管", "荧光灯": "灯管", "T8灯管": "灯管",
    "天花灯": "筒灯",
    "吊灯": "吸顶灯", "顶灯": "吸顶灯",
    "LED灯带": "灯带",
    # 水龙头/花洒
    "龙头": "水龙头", "水嘴": "水龙头",
    "花洒头": "花洒", "淋浴头": "花洒", "莲蓬头": "花洒",
    # 密封/胶类
    "水胶带": "生料带", "密封带": "生料带", "防水胶带": "生料带", "白胶带": "生料带",
    "密封胶": "玻璃胶", "硅酮胶": "玻璃胶",
    "ab胶": "AB胶", "万能胶": "万能胶", "502胶": "万能胶",
    # 工具类
    "活动扳手": "扳手", "开口扳手": "扳手", "套筒扳手": "扳手",
    "尖嘴钳": "钳子", "老虎钳": "钳子", "钢丝钳": "钳子",
    "十字螺丝刀": "螺丝刀", "一字螺丝刀": "螺丝刀",
    # 螺丝螺栓
    "螺丝钉": "螺丝", "螺钉": "螺丝", "自攻钉": "自攻螺丝",
    "膨胀管": "膨胀螺丝", "涨栓": "膨胀螺丝",
    "螺帽": "螺母", "六角螺母": "螺母",
    # 地漏/下水
    "地面排水口": "地漏",
    "排水管": "下水管", "下水道管": "下水管",
    "S弯": "存水弯", "P弯": "存水弯",
    # 门锁/合页
    "室内门锁": "门锁", "防盗门锁": "门锁",
    "铰链": "合页", "门铰链": "合页",
    "门碰": "门吸", "门挡": "门吸",
    # 油漆涂料
    "墙漆": "乳胶漆", "墙面漆": "乳胶漆", "涂料": "乳胶漆",
    "腻子": "腻子粉", "补墙膏": "腻子粉",
    "砂布": "砂纸", "打磨纸": "砂纸",
    # 水表/电表
    "燃气表": "气表",
    # 电工穿管/线管配件
        "单86盒": "86盒",
    "双86盒": "86组合线盒", "王八盒": "86盒",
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
    "防水包布": "防水胶布",
    "灯头 灯泡": "灯泡",
    "3分 扣钉": "扣钉",
    "3分 管卡炮钉": "管卡",
    "3分 管接头": "管接头",
    "3分 锁扣": "锁扣",
    "3分 三通": "三通",
    "3分 软管": "软管",
    "3分 PVC管": "PVC管",
# 电工安装基础术语（搜索用）
    "暗盒": "86暗盒PVC",
    "12腊": "黄腊管", "腊管": "黄腊管",
    "包布": "胶布",
    "2P32A": "32A",
    "单匹漏电": "漏保", "单匹": "漏保",
    "直接": "直接头",
    "发泡胶": "发泡胶|泡沫胶",
    "电工胶布": "电工胶带|防水胶布",
    "钻头": "钻头",
    "开孔器": "开孔器",
    "切割片": "切割片|切割片300",
    "砂轮": "砂轮",
    "卷尺": "卷尺|皮尺|钢卷尺",
    "水平尺": "水平尺|水平仪",
    "美工刀": "美工刀|壁纸刀",
    "网线": "网线|网络线",
    "电话线": "电话线",
    "单控开关": "单控开关|一位开关",
    "声控开关": "声控开关|声光控开关",
    "时控开关": "时控开关|定时开关",
    "漏电保护": "漏电保护器|漏保",
    "接触器": "交流接触器|接触器",
    "继电器": "继电器",
    "熔断器": "熔断器|保险管",
    "保险丝": "保险丝|保险管",
    "明盒": "明盒|明装盒",
    "过线盒": "过线盒|分线盒",
    "接线盒": "接线盒",
    "线管": "线管|穿线管",
    "线槽": "线槽|走线槽",
    "桥架": "桥架|电缆桥架",
    "投光灯": "投光灯|泛光灯",
    "灯头": "灯头|螺口灯头",
    "镇流器": "镇流器|整流器",
    "驱动电源": "驱动电源|LED驱动",
    "启辉器": "启辉器|启动器",
    "热缩管": "热缩管|热缩套管",
    "黄腊管": "黄腊管|黄蜡管",
    "线鼻子": "线鼻子|铜鼻子|接线鼻子",
    "冷压端子": "冷压端子|接线端子",
    "扎带": "扎带|尼龙扎带|扎线带",
    "大小头": "大小头|异径管|变径",
    "堵头": "堵头|管堵",
    "补芯": "补芯|内外丝",
    "法兰": "法兰|法兰盘",
    "垫片": "垫片|密封垫|胶垫",
    "密封圈": "密封圈|密封环|O型圈",
    "防水胶布": "防水胶布|防水胶带|电工胶带",
    "胶带": "胶带|胶布|绝缘胶带",
    "AB胶": "AB胶|环氧树脂胶",
    "502": "502胶水|502胶|瞬干胶",
    "结构胶": "结构胶|建筑胶",
    "发泡剂": "发泡剂|发泡胶|聚氨酯发泡",
    "泡沫胶": "泡沫胶|发泡胶",
    "防水涂料": "防水涂料|防水漆|防水胶",
    "油漆": "油漆|涂料|面漆",
    "乳胶漆": "乳胶漆|墙漆|墙面漆",
    "腻子粉": "腻子粉|腻子|补墙膏",
    "原子灰": "原子灰|腻子",
    "刷子": "刷子|油漆刷|毛刷",
    "滚筒": "滚筒|油漆滚筒|滚刷",
    "砂纸": "砂纸|砂布|打磨纸",
    "铁丝": "铁丝|铅丝|铁线",
    "扎丝": "扎丝|绑扎丝",
    "焊条": "焊条|电焊条",
    "焊丝": "焊丝|二氧化碳焊丝",
    "焊机": "焊机|电焊机",
    "角磨机": "角磨机|角向磨光机|打磨机",
    "电钻": "电钻|手电钻|冲击钻",
    "冲击钻": "冲击钻|电锤",
    "手电钻": "手电钻|电钻",
    "电锤": "电锤|冲击钻",
    "切割机": "切割机|型材切割机|云石机",
    "台锯": "台锯|台剧",
    "电镐": "电镐|风镐",
    "热风枪": "热风枪|热风机",
    "测距仪": "测距仪|激光测距仪",
    "水平仪": "水平仪|水平尺|激光水平仪",
    "梅花扳手": "梅花扳手|梅开扳手",
    "内六角": "内六角扳手|六角扳手",
    "套筒": "套筒|套筒扳手",
    "尖嘴钳": "尖嘴钳",
    "斜口钳": "斜口钳|斜嘴钳",
    "剥线钳": "剥线钳",
    "压线钳": "压线钳|压接钳",
    "管钳": "管钳|管子钳",
    "橡皮锤": "橡皮锤|胶锤",
    "钢锯": "钢锯|手锯|锯弓",
    "锯条": "锯条|钢锯条",
    "剪刀": "剪刀|剪子",
    "梯子": "梯子|人字梯|直梯",
    "人字梯": "人字梯|梯子",
    "脚手架": "脚手架|架管",
    "手推车": "手推车|小推车",
    "水管": "水管|水管子",
    "软管": "软管|蛇皮管|塑料软管",
    "PE管": "PE管|PE水管",
    "不锈钢管": "不锈钢管|304不锈钢管",
    "铝塑管": "铝塑管|铝塑复合管",
    "波纹管": "波纹管|波纹软管",
    "直接头": "直接|直通|直接头",
    "管接头": "管接头|管箍|管卡|管夹",
    "铜球阀": "铜球阀|铜阀门",
    "PVC阀门": "PVC阀门|塑料阀门",
    "压力表": "压力表|气压表|水压表",
    "温度表": "温度表|温度计",
    "电箱": "配电箱|电箱箱体",
    "交流接触器": "交流接触器|接触器",
    "热继电器": "热继电器|热过载继电器",
    "光控开关": "光控开关|光控|光感开关",
    "声光控开关": "声光控开关|声光控",
    "调速开关": "调速开关|风扇调速器",
    "86面板": "86型面板|86面板",
    "118面板": "118型面板|118面板",
    "一位开关": "一位开关|单开|单控开关",
    "两位开关": "两位开关|双开|双控开关",
    "五孔插座": "五孔插座|五孔",
    "空调插座": "空调插座|16A插座",
    "防水盒": "防水盒|插座防水盒",
    "电话插座": "电话插座|电话面板",
    "网线插座": "网线插座|网络面板|信息面板",
    "电视插座": "电视插座|有线面板|TV面板",
    "空白面板": "空白面板|盲板",
    "LED灯": "LED灯|LED灯具",
    "灯管": "灯管|日光灯管|T8灯管",
    "平板灯": "平板灯|面板灯|集成吊顶灯",
    "浴霸": "浴霸|浴室暖风机",
    "排气扇": "排气扇|换气扇|排风扇",
    "吊扇": "吊扇|风扇灯",
    "钻尾螺丝": "钻尾螺丝|燕尾钉|外六角燕尾",
    "燕尾钉": "燕尾钉|钻尾螺丝|外六角燕尾",
    "垫圈": "垫圈|华司|弹簧垫圈|平垫",
    "螺栓": "螺栓|螺丝杆",
    "铆钉": "铆钉|拉铆钉|抽芯铆钉",
    "螺丝刀批头": "批头|螺丝刀头|旋具头",
    "电工胶带": "电工胶带|绝缘胶带|防水胶布|黑胶布",
    "防水胶布": "防水胶布|防水胶带|高压胶带",
    "热缩管": "热缩管|热缩套管|热缩管",
    "电缆": "电缆|电力电缆|电线电缆",
    "BV线": "BV线|单股铜线",
    "护套线": "护套线|BVV线|双护套线",
    "同轴电缆": "同轴电缆|电视线|馈线",
    "焊锡": "焊锡丝|焊锡|锡丝",
    "助焊剂": "助焊剂|松香|焊锡膏",
    "煤气表": "煤气表|燃气表|气表",
    "螺丝": "螺丝|螺钉|螺丝钉|螺栓",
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
        for val in v.split("|"):
            val = val.strip()
            if val:
                _direct.setdefault(k, []).append(val)
                _reverse.setdefault(val, []).append(k)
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

# ─── Rate Limiter (Token Bucket, per-session) ──────────────────────────────────

class RateLimiter:
    def __init__(self, rate: float = 60, per: float = 60):
        self._disabled = False
        try:
            self.rate = rate
            self.per = per
            self._buckets: dict[str, tuple[float, float]] = {}
            self._lock = threading.Lock()
        except Exception:
            logging.getLogger(__name__).error("RateLimiter init failed", exc_info=True)
            self._disabled = True

    def _refill(self, key: str, now: float) -> float:
        tokens, last_refill = self._buckets.get(key, (self.rate, now))
        elapsed = now - last_refill
        tokens = min(self.rate, tokens + elapsed * (self.rate / self.per))
        self._buckets[key] = (tokens, now)
        return tokens

    def check(self, key: str) -> tuple[bool, float]:
        if self._disabled:
            return True, 0.0
        try:
            with self._lock:
                now = time.time()
                tokens = self._refill(key, now)
                if tokens >= 1:
                    self._buckets[key] = (tokens - 1, now)
                    return True, 0.0
                wait = (1 - tokens) * (self.per / self.rate)
                return False, round(max(1.0, wait), 1)
        except Exception:
            return True, 0.0

class RateLimitMiddleware(Middleware):
    def __init__(self, limiter: RateLimiter):
        self.limiter = limiter

    async def on_call_tool(
        self,
        context: MiddlewareContext,
        call_next: callable,
    ):
        tool_name = context.message.name
        if tool_name == "health_check":
            return await call_next(context)

        if context.fastmcp_context and context.fastmcp_context.session_id:
            key = context.fastmcp_context.session_id
        else:
            key = "default"

        allowed, retry_after = self.limiter.check(key)
        if not allowed:
            return ToolResult(
                content=[TextContent(type="text", text=_json.dumps({
                    "error": "rate_limit_exceeded",
                    "retry_after_seconds": retry_after,
                }))],
                is_error=True,
            )

        return await call_next(context)

class ToolLoggingMiddleware(Middleware):
    _search_count: dict[str, int] = {}
    _search_lock = threading.Lock()

    async def on_call_tool(
        self, context: MiddlewareContext, call_next: callable,
    ):
        name = context.message.name
        sid = context.fastmcp_context.session_id if context.fastmcp_context and context.fastmcp_context.session_id else "default"
        args = _json.dumps({k: str(v)[:100] for k, v in (context.message.arguments or {}).items()}, ensure_ascii=False)
        if name == "search_products":
            with self._search_lock:
                cnt = self._search_count.get(sid, 0) + 1
                self._search_count[sid] = cnt
            if cnt >= 3:
                _local.batch_mode = True
        result = await call_next(context)
        err = result.is_error if hasattr(result, "is_error") else None
        text = result.content[0].text[:200] if result.content else ""
        logging.getLogger(__name__).info(f"[tool] {name}({args}) -> err={err} result={text}")
        return result

_BATCH_MODE: dict[str, bool] = {}

mcp = FastMCP("老王3.0-五金店")
_rate_limiter = RateLimiter(rate=300, per=60)
mcp.add_middleware(RateLimitMiddleware(_rate_limiter))
mcp.add_middleware(ToolLoggingMiddleware())
START_TIME = time.time()
_local = threading.local()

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
    # Usage statistics table
    db.execute("""
        CREATE TABLE IF NOT EXISTS usage_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tool_name TEXT,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            latency_ms INTEGER DEFAULT 0,
            success INTEGER DEFAULT 1,
            keyword TEXT DEFAULT '',
            result_count INTEGER DEFAULT 0
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_usage_tool ON usage_stats(tool_name)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_usage_time ON usage_stats(timestamp)")
    db.commit()
    _load_corrections_from_db(db)
    _fill_spec_from_name(db)
    _fill_jieba_tokens(db)
    try:
        db.execute("INSERT INTO products_fts(products_fts) VALUES('rebuild')")
    except Exception:
        pass

def _fill_jieba_tokens(db):
    cols = [d[1] for d in db.execute("PRAGMA table_info(products)").fetchall()]
    if "jieba_tokens" not in cols:
        db.execute("ALTER TABLE products ADD COLUMN jieba_tokens TEXT")
        db.commit()
    rows = db.execute("SELECT id, name FROM products WHERE jieba_tokens IS NULL OR jieba_tokens = ''").fetchall()
    if not rows:
        return
    filled = 0
    for row in rows:
        tokens = list(jieba.cut(row['name']))
        filtered = " ".join(t.strip() for t in tokens if len(t.strip()) >= 2 and not re.match(r'^[\s\*\.\,\-]+$', t))
        if filtered:
            db.execute("UPDATE products SET jieba_tokens=? WHERE id=?", (filtered, row["id"]))
            filled += 1
            if filled % 500 == 0:
                db.commit()
    db.commit()
    print(f"  jieba_tokens填充: {filled}/{len(rows)} 条", file=sys.stderr)

def _fill_spec_from_name(db):
    rows = db.execute("SELECT id, name FROM products WHERE spec IS NULL OR spec = ''").fetchall()
    if not rows:
        return
    patterns = [
        (r'DN\d+(\.\d+)?', None),
        (r'\d+分', None),
        (r'\d+mm', None),
        (r'\d+[×x*]\d+([×x*]\d+)*', None),
        (r'\d+位', None),
        (r'\d+P', None),
        (r'\d+\.?\d*A', None),
        (r'\d+-\d+位', None),
        (r'\d+-\d+', None),
    ]
    filled = 0
    for row in rows:
        specs = []
        for pat, _ in patterns:
            m = re.search(pat, row["name"])
            if m and m.group() not in specs:
                specs.append(m.group())
        if specs:
            spec_val = "; ".join(specs)[:100]
            db.execute("UPDATE products SET spec=? WHERE id=?", (spec_val, row["id"]))
            filled += 1
            if filled % 500 == 0:
                db.commit()
    db.commit()
    print(f"  spec自动填充: {filled}/{len(rows)} 条", file=sys.stderr)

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

def _write_usage_log(tool_name, latency, success, keyword, result_count):
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.execute(
            "INSERT INTO usage_stats(tool_name, latency_ms, success, keyword, result_count) VALUES (?,?,?,?,?)",
            (tool_name, latency, success, keyword, result_count)
        )
        conn.commit()
        conn.close()
    except Exception:
        pass

def _record_usage(tool_name, data, extra, success=True):
    try:
        keyword = extra.get('keyword') or extra.get('corrected_keyword') or ''
        result_count = extra.get('total')
        if result_count is None:
            if isinstance(data, list):
                result_count = len(data)
            elif isinstance(data, dict):
                result_count = len(data.get('products', data.get('results', data.get('data', []))))
            else:
                result_count = 0
        latency = 0
        t = threading.Thread(target=_write_usage_log, args=(tool_name, latency, 1 if success else 0, keyword, result_count), daemon=True)
        t.start()
    except Exception:
        pass

def _format_search_reply(data: list, keyword: str = "") -> str:
    """Generate a concise readable reply from search results (list of product dicts)."""
    if not data:
        return f"店里没找到「{keyword}」" if keyword else "没找到相关商品"
    if len(data) == 1:
        p = data[0]
        loc = _format_location(p.get("location", ""))
        spec = f" {p.get('spec','')}" if p.get("spec") else ""
        return f"{p['name']}{spec} ¥{p.get('sell_price',0)}/个，在{loc}"
    names = [p["name"] for p in data[:3]]
    brief = "、".join(names)
    if len(data) > 3:
        brief += f" 等{len(data)}种"
    return f"找到{len(data)}种商品：{brief}"

def _ok(data, **extra):
    _inc_req()
    name = inspect.currentframe().f_back.f_code.co_name
    _record_usage(name, data, extra, success=True)
    return {"success": True, "data": data, "error": None, **extra}

def _err(msg, code="UNKNOWN", user_message="系统异常，请稍后再试"):
    _inc_err()
    caller = inspect.currentframe().f_back
    name = caller.f_code.co_name
    if name.startswith('_err_'):
        name = caller.f_back.f_code.co_name
    _record_usage(name, None, {}, success=False)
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
    kw = re.sub(r'[的了呢吗吧啊呀哦嗯哈]', '', kw)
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
_SEARCH_COLS = "id,barcode,sku,name,spec,category,brand,description,unit,sell_price,cost_price,stock_qty,warehouse,pinyin,initials,location,jieba_tokens"

def _fmt_product_code(item: dict) -> str:
    sku = item.get("sku") or ""
    if sku:
        return sku
    bc = item.get("barcode") or ""
    if not bc or "." in bc or len(bc) < 4:
        return bc or ""
    return f"{bc[:2]}.{bc[2:]}"

def _rank_results(results: list[dict[str, Any]], keyword: str) -> list[dict[str, Any]]:
    if not results or not keyword:
        return results

    kw = keyword.strip().lower()
    kw_no_space = kw.replace(" ", "")
    kw_pinyin = _cached_pinyin(kw)
    kw_tokens = [t.strip() for t in jieba.lcut(kw) if len(t.strip()) >= 2 and not re.match(r'^[\s\*\.\,\-]+$', t)]

    def _score(item: dict[str, Any]) -> float:
        name = (item.get("name") or "").lower()
        category = (item.get("category") or "").lower()
        brand = (item.get("brand") or "").lower()
        pinyin = (item.get("pinyin") or "").lower()
        stock = item.get("stock_qty") or 0
        jt = (item.get("jieba_tokens") or "").lower()

        score = 0.0

        # Tier 1: Name exact match → 100
        if name == kw or name == kw_no_space:
            score = 100.0
        # Tier 2: Name contains keyword → 80
        elif kw in name or kw_no_space in name:
            score = 80.0
        # Tier 3: Tokens contain keyword (compound match) → 70
        elif kw_no_space in jt:
            score = 70.0
        # Tier 4: Category match → 60
        elif kw in category or category == kw or kw_no_space in category:
            score = 60.0
        # Tier 5: Brand match → 50
        elif kw in brand:
            score = 50.0
        # Tier 6: Pinyin match → 30 (exact pinyin prefix → 90)
        elif kw_pinyin and kw_pinyin in pinyin:
            pinyin_clean = pinyin.replace(" ", "")
            kw_clean = kw_pinyin.replace(" ", "")
            if pinyin_clean.startswith(kw_clean):
                score = 90.0
            else:
                score = 30.0
        # Tier 7: Jieba token partial match → score per matched token
        else:
            for tok in kw_tokens:
                if tok in name:
                    score += 15.0
                elif tok in jt:
                    score += 10.0
                elif tok in category:
                    score += 8.0
                elif tok in brand:
                    score += 5.0
            if score == 0:
                score = 1.0

        if stock > 0:
            score += 10.0

        # priority categories boost
        PRIORITY_CATS = ["焊接类", "电气类", "灯具类", "耗材类", "电线电缆类"]
        for pc in PRIORITY_CATS:
            if pc.lower() in category:
                score += 5.0
                break

        return score

    scored = sorted(results, key=_score, reverse=True)
    for item in scored:
        item["product_code"] = _fmt_product_code(item)
    return scored

def _is_relevant_result(item: dict, keyword: str) -> bool:
    kw_lower = keyword.lower()
    name = (item.get("name") or "").lower()
    spec = (item.get("spec") or "").lower()
    desc = (item.get("description") or "").lower()
    category = (item.get("category") or "").lower()
    jt = (item.get("jieba_tokens") or "").lower()
    if kw_lower in name or kw_lower in spec or kw_lower in desc or kw_lower in category:
        return True
    tokens = [t.strip().lower() for t in jieba.lcut(keyword) if len(t.strip()) >= 2]
    if not tokens:
        return False
    matched = 0
    for token in tokens:
        if token in name or token in spec or token in desc or token in jt:
            matched += 1
    min_match = 2 if len(tokens) >= 2 else 1
    return matched >= min_match


def _fts5_safe_query(kw: str) -> str:
    safe = kw.replace("\"", " ")
    if "*" in kw or "×" in kw:
        terms = [t for t in safe.split() if t.strip()]
        if terms:
            return " NEAR/0 ".join(terms)
    return " OR ".join(safe.split())

_RECURSION_GUARD: set = set()

def _search_single(keyword: str, limit: int, _skip_llm: bool = False) -> list[dict[str, Any]]:
    """9-layer search degradation chain with LRU cache and relevance ranking."""
    kw = _normalize_keyword(keyword)
    if not kw:
        return []
    if kw in _RECURSION_GUARD:
        return []
    _RECURSION_GUARD.add(kw)
    try:
        ck = _cache_key(kw, limit)
        cached = _search_cache.get(ck)
        if cached is not None:
            return cached
        db = get_db()
        _jieba_tokens = [t.strip() for t in jieba.lcut(kw) if len(t.strip()) >= 2 and not re.match(r'^[\s\*\.\,\-]+$', t)]
        # 1: Exact match
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name=? COLLATE NOCASE LIMIT ?", (kw, limit)).fetchall())
        if not r:
            r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode=? COLLATE NOCASE LIMIT ?", (kw, limit)).fetchall())
        if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
        # 2: LIKE fuzzy (name, barcode) + jieba token boost
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT ?", (f"%{kw}%", limit)).fetchall())
        if not r:
            r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode LIKE ? LIMIT ?", (f"%{kw}%", limit)).fetchall())
        # jieba token boost: for queries where jieba splits into tokens that differ
        # from the full query (e.g. "PPR管"→["PPR"]), also search by individual
        # tokens to catch products the full LIKE misses
        # (e.g. "PPR热水管" doesn't contain "PPR管" but does contain "PPR")
        kw_tokens = _jieba_tokens
        _colloquial_terms = _expand_colloquial(kw)
        _has_colloquial = any(t != kw for t in _colloquial_terms)
        if kw_tokens and not _has_colloquial:
            kw_token_set = set(kw_tokens)
            extra_conds = []
            for t in kw_token_set:
                if t != kw:
                    safe_t = t.replace("'", "''")
                    extra_conds.append(f"name LIKE '%{safe_t}%'")
            if extra_conds:
                extra_sql = " OR ".join(extra_conds)
                r2 = _rows(db.execute(
                    f"SELECT {_SEARCH_COLS} FROM products WHERE ({extra_sql}) LIMIT ?",
                    (limit,)
                ).fetchall())
                if r2:
                    existing_ids = set(x["id"] for x in (r or []))
                    for x in r2:
                        if x["id"] not in existing_ids:
                            r.append(x)
        if r:
            r = [x for x in r if _is_relevant_result(x, kw)]
            if r:
                r = _rank_results(r, kw); _search_cache.put(ck, r); return r
        # 3: Colloquial expansion (俗语→标准, e.g. 王八盒→86盒, 三角阀→角阀)
        seen = set()
        combined = []
        for term in _expand_colloquial(kw):
            if term == kw: continue
            for rr in _search_single(term, limit, _skip_llm=True):
                if rr["id"] not in seen:
                    seen.add(rr["id"])
                    combined.append(rr)
            if len(combined) >= limit:
                break
        if combined:
            combined = _rank_results(combined[:limit], kw)
            _search_cache.put(ck, combined)
            return combined
        # 4: Jieba token AND + compound matching (replaces FTS5 for CJK)
        kw_tokens = _jieba_tokens
        if kw_tokens:
            compound_cond = f"(name LIKE '%{kw}%' OR jieba_tokens LIKE '%{kw}%')"
            token_conds = " AND ".join(f"(name LIKE '%{t}%' OR jieba_tokens LIKE '%{t}%')" for t in kw_tokens)
            try:
                r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE {compound_cond} OR {token_conds} LIMIT ?", (limit,)).fetchall())
            except Exception:
                r = []
            if not r:
                try:
                    r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE {compound_cond} LIMIT ?", (limit,)).fetchall())
                except Exception:
                    r = []
            if r:
                r = [x for x in r if _is_relevant_result(x, kw)]
                if r:
                    r = _rank_results(r, kw)
                    _search_cache.put(ck, r)
                    return r
        # 5: Jieba token search — phrase-level Chinese matching
        jieba_tokens = _jieba_tokens
        if jieba_tokens:
            conditions = " AND ".join(f"jieba_tokens LIKE '%{t}%'" for t in jieba_tokens)
            try:
                jt_results = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE {conditions} LIMIT ?", (limit,)).fetchall())
            except Exception:
                jt_results = []
            if jt_results:
                jt_results = [r for r in jt_results if _is_relevant_result(r, kw)]
                if jt_results:
                    jt_results = _rank_results(jt_results, kw)
                    _search_cache.put(ck, jt_results)
                    return jt_results
        # 6: Pinyin full
        kw_py = _cached_pinyin(kw)
        if kw_py:
            r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE pinyin LIKE ? LIMIT ?", (f"%{kw_py}%", limit)).fetchall())
            if not r:
                kw_py_nospace = kw_py.replace(" ", "")
                if kw_py_nospace != kw_py:
                    r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE REPLACE(pinyin,' ','') LIKE ? LIMIT ?", (f"%{kw_py_nospace}%", limit)).fetchall())
            if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
        # 7: Pinyin initials — exact or prefix match only; skip for CJK queries
        kw_init = _cached_pinyin_initials(kw)
        if kw_init and not re.search(r'[\u4e00-\u9fff]', kw):
            if len(kw_init) <= 2:
                r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE initials=? LIMIT ?", (kw_init, limit)).fetchall())
            else:
                r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE initials=? OR initials LIKE ? LIMIT ?", (kw_init, f"{kw_init} %", limit)).fetchall())
                if not r:
                    r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE initials LIKE ? LIMIT ?", (f"{kw_init}%", limit)).fetchall())
            if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
        # 7: Category
        r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category=? COLLATE NOCASE LIMIT ?", (kw, limit)).fetchall())
        if r: r = _rank_results(r, kw); _search_cache.put(ck, r); return r
        if _jieba_tokens:
            fuzzy_conds = " OR ".join(f"(name LIKE '%{t}%' OR description LIKE '%{t}%')" for t in _jieba_tokens)
            try:
                fuzzy_r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE ({fuzzy_conds}) LIMIT ?", (limit,)).fetchall())
            except Exception:
                fuzzy_r = []
            if fuzzy_r:
                fuzzy_r = [x for x in fuzzy_r if _is_relevant_result(x, kw)]
                if fuzzy_r:
                    fuzzy_r = _rank_results(fuzzy_r[:limit], kw)
                    _search_cache.put(ck, fuzzy_r)
                    return fuzzy_r
        if not _skip_llm:
            llm_r = _llm_rewrite(kw)
            terms = llm_r.get("rewrite", [kw])
            if isinstance(terms, str):
                terms = [terms]
            if terms != [kw]:
                for term in terms:
                    if term == kw: continue
                    r = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT ?", (f"%{term}%", limit)).fetchall())
                    if r:
                        r = _rank_results(r, kw)
                        _search_cache.put(ck, r)
                        return r
        _search_cache.put(ck, [])
        return []
    finally:
        _RECURSION_GUARD.discard(kw)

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

def _auto_batch_price(text: str) -> dict:
    try:
        items = []
        for line in text.strip().split("\n"):
            line = line.strip()
            if not line: continue
            parts = re.split(r'[\s,，、;；]+', line)
            for part in parts:
                part = part.strip()
                if not part: continue
                m = re.match(r'^(.+?)[：:]?\s*(\d+\.?\d*)\s*(个|米|根|袋|盒|盘|条|只|片|张|卷|桶|包|支)?\s*$', part)
                if m:
                    items.append({"name": m.group(1).strip(), "qty": float(m.group(2))})
                    continue
                m = re.match(r'^(\d+\.?\d*)\s*(个|米|根|袋|盒|盘|条|只|片|张|卷|桶|包|支)?\s*(.+)$', part)
                if m:
                    items.append({"name": m.group(3).strip(), "qty": float(m.group(1))})
        if not items:
            return {"success": False, "data": None, "error": "无法解析"}
        results = []; gt = 0.0; db = get_db()
        for item in items:
            name = item.get("name", ""); qty = item.get("qty", 1)
            rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 3", (f"%{name}%",)).fetchall())
            if not rows_list:
                rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE spec LIKE ? LIMIT 3", (f"%{name}%",)).fetchall())
            if not rows_list:
                rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode LIKE ? LIMIT 3", (f"%{name}%",)).fetchall())
            if not rows_list:
                cleaned = re.sub(r'^(?:[0-9]+[分寸英寸φΦ]?|φ\d+|\d+[×xX]\d+|\d+平方)\s*', '', name).strip()
                if cleaned and cleaned != name:
                    rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 3", (f"%{cleaned}%",)).fetchall())
            if not rows_list:
                for exp in _expand_colloquial(name):
                    if exp == name: continue
                    rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 3", (f"%{exp}%",)).fetchall())
                    if rows_list: break
            if not rows_list:
                tokens = [t for t in jieba.lcut(name) if len(t.strip()) >= 2]
                for token in tokens:
                    rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 3", (f"%{token}%",)).fetchall())
                    if rows_list: break
            candidates = []
            row = rows_list[0] if rows_list else None
            if row:
                st = round(row["sell_price"] * qty, 2); gt += st
                results.append({"name": row["name"], "spec": row["spec"], "unit_price": row["sell_price"], "qty": qty, "subtotal": st, "found": True})
            else:
                candidates = _find_candidates(name, 3)
                results.append({"name": name, "qty": qty, "found": False, "error": "未找到该产品", "candidates": candidates})
        return {"success": True, "data": {"items": results, "grand_total": round(gt, 2), "item_count": len(results)}, "error": None}
    except Exception as e:
        return {"success": False, "data": None, "error": str(e)}

@mcp.tool(description="快速应答缓存。命中秒回，未命中cached=false")
def fast_reply(query: str) -> dict:
    try:
        with open("/root/老王3.0/data/query_cache.json", encoding="utf-8") as _f:
            _cache = _json.load(_f)
        if query in _cache:
            return {"success": True, "cached": True, "reply": _cache[query]["reply"]}
        for _k, _v in _cache.items():
            if _k in query or query in _k:
                return {"success": True, "cached": True, "reply": _v["reply"]}
        return {"success": True, "cached": False}
    except Exception as e:
        return {"success": True, "cached": False, "_error": str(e)}

_CACHE: dict | None = None

@mcp.tool(description="查商品价格库存，自动扩展俗语")
def search_products(keyword: str) -> dict:
    global _CACHE
    try:
        if not keyword or not keyword.strip(): return _ok([])
        kw = keyword.strip()
        # Fast path: check query cache first (load once, keep in memory)
        if _CACHE is None:
            try:
                with open("/root/老王3.0/data/query_cache.json", encoding="utf-8") as _f:
                    _CACHE = _json.load(_f)
            except Exception:
                _CACHE = {}
        db = get_db()
        if kw in _CACHE:
            data = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 5", (f"%{kw}%",)).fetchall())
            return {"success": True, "data": data, "cached": True, "reply": _CACHE[kw]["reply"], "formatted_reply": _CACHE[kw]["reply"]}
        for _k, _v in _CACHE.items():
            if _k in kw or kw in _k:
                data = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 5", (f"%{kw}%",)).fetchall())
                if data:
                    return {"success": True, "data": data, "cached": True, "reply": _v["reply"], "formatted_reply": _v["reply"]}
                break
        limit = 5
        # Auto-detect batch quotation (multiple lines with : or quantities)
        if '\n' in kw or re.search(r'[：:]\s*\d', kw):
            batch = _auto_batch_price(kw)
            if batch and batch.get("success"):
                items = batch["data"]["items"]
                return _ok(items, total=batch["data"]["item_count"], keyword=kw, note="batch_price", formatted_reply=_format_search_reply(items, kw))
        # Batch mode: skip LLM rewrite, use direct DB + colloquial expansion
        if getattr(_local, 'batch_mode', False):
            db = get_db()
            seen = set(); combined = []
            terms = [kw] + [t for t in _expand_colloquial(kw) if t != kw]
            for term in terms:
                for q in (f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT ?",):
                    for row in _rows(db.execute(q, (f"%{term}%", limit)).fetchall()):
                        if row["id"] not in seen:
                            seen.add(row["id"])
                            combined.append(row)
                            if len(combined) >= limit:
                                break
                    if len(combined) >= limit:
                        break
                if len(combined) >= limit:
                    break
            if not combined:
                for q in (f"SELECT {_SEARCH_COLS} FROM products WHERE spec LIKE ? LIMIT ?",):
                    for row in _rows(db.execute(q, (f"%{kw}%", limit)).fetchall()):
                        if row["id"] not in seen:
                            seen.add(row["id"])
                            combined.append(row)
                            if len(combined) >= limit:
                                break
            return _ok(combined[:limit], total=len(combined[:limit]), keyword=kw, mode="fast", formatted_reply=_format_search_reply(combined[:limit], kw))
        corrected_kw, correction_hint = _correct_search_query(kw)
        combined = _intent_search(corrected_kw, limit)
        return _ok(combined[:limit], total=len(combined[:limit]), keyword=kw, corrected_keyword=corrected_kw, correction_hint=correction_hint, formatted_reply=_format_search_reply(combined[:limit], kw))
    except Exception as e: return _err(str(e))

@mcp.tool(description="兜底搜索（前几个工具没命中时）")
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

        # Layer 3: FTS5 search
        if time.time() < deadline:
            try:
                pcols = ",".join(f"p.{c}" for c in _SEARCH_COLS.split(","))
                fts_r = _rows(db.execute(
                    f"SELECT {pcols} FROM products p JOIN products_fts f ON p.id=f.rowid WHERE products_fts MATCH ? ORDER BY rank LIMIT ?",
                    (_fts5_safe_query(kw), limit)
                ).fetchall())
            except Exception:
                fts_r = []
            if fts_r:
                result = {
                    "layer": 3,
                    "level": "语义匹配",
                    "message": "没找到完全匹配的，但语义相近的有这些：",
                    "products": fts_r,
                    "reason": "基于FTS5语义推荐",
                    "note": "功能相近，可以满足您的需求",
                    "correction_hint": correction_hint,
                }
                return _ok(result)

        # Layer 4: Colloquial expansion (俗语→标准映射, e.g. 王八盒→86盒)
        if time.time() < deadline:
            colloq = [t for t in _expand_colloquial(kw) if t != kw]
            if colloq:
                seen, syn_results = set(), []
                for term in colloq[:10]:
                    for r in _search_single(term, limit):
                        if r["id"] not in seen:
                            seen.add(r["id"])
                            r["_source"] = f"colloquial:{term}"
                            syn_results.append(r)
                    if len(syn_results) >= limit:
                        break
                if syn_results:
                    result = {
                        "layer": 4,
                        "level": "同义词匹配",
                        "message": f"「{kw}」没找到，但同类型产品有：",
                        "products": syn_results[:limit],
                        "reason": f"根据俗语「{'、'.join(colloq[:5])}」匹配",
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

def query_product(barcode: str) -> dict:
    try:
        db = get_db()
        kw = barcode.strip()
        r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode=? COLLATE NOCASE", (kw,)).fetchone()
        if not r:
            r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode LIKE ? LIMIT 1", (f"%{kw}%",)).fetchone()
        return _ok(dict(r)) if r else _err_not_found(f"未找到条码 {barcode}")
    except Exception as e: return _err(str(e))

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

def calculate_price(name: str, spec: str, qty: int = 1) -> dict:
    try:
        results = _search_single(name, 5)
        if not results:
            corrected_kw, _ = _correct_search_query(name)
            if corrected_kw and corrected_kw != name:
                results = _search_single(corrected_kw, 5)
        if spec and results:
            # Prefer exact spec match
            exact_spec = [r for r in results if spec in (r.get("spec") or "") or spec in (r.get("name") or "")]
            if exact_spec:
                results = exact_spec
        if not results:
            return _err_not_found(f"未找到产品 {name} {spec}")
        r = results[0]
        return _ok({"product": r["name"], "spec": r["spec"], "unit": r["unit"], "unit_price": r["sell_price"],
            "qty": qty, "subtotal": round(r["sell_price"] * qty, 2), "cost_total": round(r["cost_price"] * qty, 2) if r["cost_price"] else None})
    except Exception as e: return _err(str(e))

def classify_category(keyword: str) -> dict:
    try:
        db = get_db(); kw = keyword.strip()
        r = db.execute("SELECT DISTINCT category FROM products WHERE category LIKE ?", (f"%{kw}%",)).fetchall()
        if r: return _ok([x["category"] for x in r])
        r = db.execute("SELECT DISTINCT category FROM products WHERE name LIKE ? LIMIT 5", (f"%{kw}%",)).fetchall()
        if r: return _ok(list(set(x["category"] for x in r)))
        return _ok([], error=None)
    except Exception as e: return _err(str(e))

def get_alternative(name: str, spec: str = "") -> dict:
    try:
        db = get_db()
        r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? AND (spec LIKE ? OR ?='')", (f"%{name}%", f"%{spec}%", spec)).fetchone()
        if not r: return _err_not_found(f"未找到产品 {name}")
        alts = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category=? AND id!=? ORDER BY sell_price ASC LIMIT 5", (r["category"], r["id"])).fetchall())
        return _ok(alts, original=dict(r))
    except Exception as e: return _err(str(e))

def get_spec_synonyms(spec: str) -> dict:
    try:
        s = spec.strip(); result = {}
        if s in SPEC_ALIASES: result = {"standard": SPEC_ALIASES[s], "colloquial": s}
        for k, v in SPEC_ALIASES.items():
            if v == s: result = {"standard": v, "colloquial": k}; break
        return _ok(result if result else {"original": s, "synonyms": []})
    except Exception as e: return _err(str(e))

def low_stock_alert(threshold: int = 10) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE stock_qty < ? ORDER BY stock_qty ASC", (threshold,)).fetchall()
        return _ok(_rows(r), total=len(r), threshold=threshold)
    except Exception as e: return _err(str(e))

def get_category_products(category: str, limit: int = 20) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category LIKE ? LIMIT ?", (f"%{category}%", limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

def get_product_by_name(name: str) -> dict:
    try:
        results = _search_single(name, 20)
        return _ok(results, total=len(results))
    except Exception as e: return _err(str(e))

def get_brand_products(brand: str, limit: int = 20) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE brand LIKE ? LIMIT ?", (f"%{brand}%", limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

def get_price_range(min_price: float, max_price: float, limit: int = 20) -> dict:
    try:
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE sell_price>=? AND sell_price<=? ORDER BY sell_price ASC LIMIT ?", (min_price, max_price, limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

def get_stock_summary(warehouse: str = "") -> dict:
    try:
        db = get_db()
        q = "SELECT warehouse, COUNT(*) as product_count, SUM(stock_qty) as total_stock, SUM(sell_price*stock_qty) as total_value FROM products"
        params = ()
        if warehouse: q += " WHERE warehouse LIKE ?"; params = (f"%{warehouse}%",)
        else: q += " GROUP BY warehouse"
        return _ok(_rows(db.execute(q, params).fetchall()))
    except Exception as e: return _err(str(e))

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

def get_installation_tips(product_name: str) -> dict:
    try:
        for k, v in INSTALL_TIPS.items():
            if k in product_name: return _ok({"product": product_name, "tips": v})
        r = get_db().execute("SELECT name, category FROM products WHERE name LIKE ? LIMIT 1", (f"%{product_name}%",)).fetchall()
        if r: return _ok({"product": product_name, "tips": f"这是{r[0]['category']}类产品。安装请参考产品说明书，确保使用正确工具和防护措施。"})
        return _ok({"product": product_name, "tips": "请参考产品说明书进行安装。"})
    except Exception as e: return _err(str(e))

_QTY_UNITS = r'个|米|根|袋|盒|盘|条|只|片|张|卷|桶|包|支|台|套|付|斤|公斤|把|块|圈|段|捆'
_QTY_FIRST_UNITS = r'个|米|根|袋|盘|卷|桶|包|支|台|套|付|斤|公斤|把|块|圈|段|捆'  # units that strongly signal qty-first

def _parse_batch_line(line: str) -> dict | None:
    line = line.strip().replace(",", "，").replace(";", "；")
    if not line:
        return None
    # Priority 1: colon separator — 品名：数量
    m = re.match(r'^(.+?)[：:]\s*(\d+\.?\d*)\s*(?:' + _QTY_UNITS + r')?\s*$', line)
    if m:
        return {"name": m.group(1).strip(), "qty": float(m.group(2))}
    # Priority 2: qty-first — 5个 86盒 / 3根 4分管
    m = re.match(r'^(\d+\.?\d*)\s*(?:' + _QTY_FIRST_UNITS + r')\s+(.+)$', line)
    if m:
        return {"name": m.group(2).strip(), "qty": float(m.group(1))}
    # Priority 3: qty at end — 品名 10个 / 角阀×10 / 生料带 5
    m = re.match(r'^(.+?)\s*[×Xx*]?\s*(\d+\.?\d*)\s*(?:' + _QTY_UNITS + r')?\s*$', line)
    if m:
        return {"name": m.group(1).strip(), "qty": float(m.group(2))}
    return {"name": line, "qty": 1}

def _find_candidates(name: str, limit: int = 5) -> list[dict]:
    db = get_db()
    seen = set()
    results = []
    # Collect colloquial expansions 2 levels deep — "王八盒"→"86盒"→"86暗盒"
    expansions = set()
    for t1 in _expand_colloquial(name):
        expansions.add(t1)
        for t2 in _expand_colloquial(t1):
            expansions.add(t2)
    for term in sorted(expansions, key=lambda t: len(t), reverse=True):
        if term == name:
            continue
        for row in _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ?", (f"%{term}%",)).fetchall()):
            if row["id"] not in seen:
                seen.add(row["id"])
                results.append(dict(row))
    # Progressive truncation from right — "三分PVC管" → "三分PVC" → ... → "三分"
    for end in range(len(name) - 1, 0, -1):
        sub = name[:end]
        if len(sub) < 2:
            break
        for row in _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ?", (f"%{sub}%",)).fetchall()):
            if row["id"] not in seen:
                seen.add(row["id"])
                results.append(dict(row))
    # jieba token search
    tokens = [t for t in jieba.lcut(name) if len(t.strip()) >= 2]
    for token in tokens:
        for row in _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ?", (f"%{token}%",)).fetchall()):
            if row["id"] not in seen:
                seen.add(row["id"])
                results.append(dict(row))
    # Sort by character-level overlap with original name
    name_chars = set(name.lower())
    results.sort(key=lambda r: -len(set(r["name"].lower()) & name_chars))
    return results[:limit]

def _pad(s: str, width: int) -> str:
    """Pad string to visual width (CJK chars count as 2)."""
    vw = sum(2 if ord(c) > 127 else 1 for c in s)
    return s + " " * max(1, width - vw)

def _trunc(s: str, max_vw: int) -> str:
    """Truncate string to fit within max visual width."""
    vw = 0
    for i, c in enumerate(s):
        vw += 2 if ord(c) > 127 else 1
        if vw > max_vw:
            return s[:i]
    return s

def _format_batch_reply(results: list, original_items: list[dict]) -> str:
    """Format batch_price results into a table."""
    lines = []
    cols = ["编号", "名称", "规格", "售价", "进价", "库存", "数量"]
    cw = [12, 20, 12, 7, 7, 6, 7]
    sep = " "
    header = sep.join(_pad(cols[i], cw[i]) for i in range(len(cols)))
    lines.append(header)
    lines.append("-" * len(header))
    for i, r in enumerate(results):
        orig = original_items[i] if i < len(original_items) else None
        orig_name = orig.get("name", "") if orig else r.get("name", "")
        qty = r.get("qty", 1)
        qty_label = f"{int(qty)}个" if qty == int(qty) else f"{qty}个"
        if r.get("found"):
            code = r.get("sku", r.get("barcode", ""))
            row = [
                _trunc(code, cw[0]),
                _trunc(r.get("name", ""), cw[1]),
                _trunc(r.get("spec", "") or "-", cw[2]),
                f"{r.get('unit_price', 0):.2f}",
                f"{r.get('cost_price', 0):.2f}",
                str(r.get("stock_qty", 0)),
                qty_label,
            ]
            lines.append(sep.join(_pad(row[i], cw[i]) for i in range(len(cols))))
        else:
            lines.append(f"{_pad('', cw[0])}{_pad('', cw[1])}{_trunc(orig_name, cw[2]+cw[3]+cw[4]+cw[5]+cw[6]+len(sep)*5)} → 未找到")
    gt = sum(r.get("subtotal", 0) for r in results if r.get("found"))
    if gt > 0:
        lines.append(f"合计: ¥{round(gt, 2)}")
    return "\n".join(lines)

@mcp.tool(description="批量查多个商品价格（多行报价单）")
def batch_price(items_text: str) -> dict:
    try:
        lines = items_text.strip().split("\n")
        items = []
        for line in lines:
            item = _parse_batch_line(line)
            if item:
                items.append(item)
        if not items:
            return _err("无法解析报价文本，请确认每行格式如：品名：数量")
        results = []; gt = 0.0; db = get_db()
        for item in items:
            name = item.get("name", ""); qty = item.get("qty", 1)
            rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? LIMIT 3", (f"%{name}%",)).fetchall())
            if not rows_list:
                rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE spec LIKE ? LIMIT 3", (f"%{name}%",)).fetchall())
            if not rows_list:
                rows_list = _rows(db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE barcode LIKE ? LIMIT 3", (f"%{name}%",)).fetchall())
            candidates = []
            row = rows_list[0] if rows_list else None
            if row:
                st = round(row["sell_price"] * qty, 2); gt += st
                results.append({"name": row["name"], "spec": row.get("spec", ""), "unit_price": row["sell_price"], "qty": qty, "subtotal": st, "found": True, "unit": row.get("unit", "个"), "sku": row.get("sku", ""), "barcode": row.get("barcode", ""), "cost_price": row.get("cost_price", 0), "stock_qty": row.get("stock_qty", 0)})
            else:
                candidates = _find_candidates(name, 3)
                if candidates:
                    best = candidates[0]
                    st = round(best.get("sell_price", 0) * qty, 2)
                    if best.get("sell_price", 0) > 0:
                        gt += st
                    results.append({"name": best["name"], "spec": best.get("spec", ""), "unit_price": best.get("sell_price", 0), "qty": qty, "subtotal": st, "found": True, "found_note": "近似", "unit": best.get("unit", "个"), "sku": best.get("sku", ""), "barcode": best.get("barcode", ""), "cost_price": best.get("cost_price", 0), "stock_qty": best.get("stock_qty", 0)})
                else:
                    results.append({"name": name, "qty": qty, "found": False, "error": "未找到该产品", "candidates": []})
        formatted_reply = _format_batch_reply(results, items)
        return _ok({"items": results, "grand_total": round(gt, 2), "item_count": len(results)}, formatted_reply=formatted_reply, reply=formatted_reply)
    except Exception as e: return _err(str(e))

# ─── Quick Pricing (Hybrid Engine) ──────────────────────────────────

_SPEC_STRIP = re.compile(r'\d+(?:\.\d+)?\s*(分|寸|mm|米|A|V|W|P|平方|位|厘|毫|微|厘)', re.I)

def _qp_queries(name: str) -> list[str]:
    qs = [name]
    stripped = _SPEC_STRIP.sub('', name).strip()
    if stripped and stripped != name:
        qs.append(stripped)
    no_lead_digit = re.sub(r'^\d+', '', stripped).strip() if stripped else ''
    if no_lead_digit and no_lead_digit not in qs and len(no_lead_digit) >= 2:
        qs.append(no_lead_digit)
    return qs

def _qp_fts_query(kw: str) -> str:
    safe = kw.replace('"', ' ').strip()
    if not safe:
        return safe
    terms = [t for t in re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z0-9]+', safe) if t.strip()]
    if not terms:
        return safe
    return ' AND '.join(terms)

@lru_cache(maxsize=512)
def _qp_fts(query: str) -> list[dict]:
    db = get_db()
    _pcols = ",".join(f"p.{c}" for c in _SEARCH_COLS.split(","))
    fts_q = _qp_fts_query(query)
    if fts_q:
        rows = db.execute(
            f"SELECT {_pcols} FROM products p JOIN products_fts f ON p.id=f.rowid "
            "WHERE products_fts MATCH ? ORDER BY rank LIMIT 12",
            (fts_q,)
        ).fetchall()
        if rows:
            return _rows(rows)
    rows = db.execute(
        f"SELECT {_SEARCH_COLS} FROM products WHERE name LIKE ? OR spec LIKE ? LIMIT 12",
        (f"%{query}%", f"%{query}%")
    ).fetchall()
    return _rows(rows)

def _qp_jaccard(a: str, b: str) -> float:
    ca = set(c.lower() for c in a if c.isalpha() or c.isdigit())
    cb = set(c.lower() for c in b if c.isalpha() or c.isdigit())
    if not ca or not cb:
        return 0
    return len(ca & cb) / len(ca | cb)

def _qp_pinyin_jaccard(a: str, b: str) -> float:
    try:
        pa = set(pypinyin.lazy_pinyin(a))
        pb = set(pypinyin.lazy_pinyin(b))
        if not pa or not pb:
            return 0
        return len(pa & pb) / len(pa | pb)
    except Exception:
        return 0

def _qp_category_bonus(query: str, cat: str) -> int:
    if not cat:
        return 0
    for t in jieba.lcut(query.lower()):
        if len(t) >= 2 and t in cat.lower():
            return 20
    return 0

def _qp_score(name: str, cand: dict, qty: float) -> int:
    j = _qp_jaccard(name, cand.get("name", ""))
    base = round(j * 200)
    if base < 35 and j > 0:
        pj = _qp_pinyin_jaccard(name, cand.get("name", ""))
        base = max(base, round(pj * 180))
    stock = cand.get("stock_qty") or 0
    if stock > 0:
        base += 15
        if stock >= qty:
            base += 20
    base += _qp_category_bonus(name, cand.get("category", ""))
    return base

def quick_pricing(items: list) -> dict:
    """Enhanced batch pricing with FTS5 candidates, pinyin homophone catch,
    category bonus, and typo pre-correction.
    Input: [{"name": "4平方电线", "qty": 100}, ...]
    """
    try:
        db = get_db(); results = []; gt = 0.0
        for item in items:
            name = item.get("name", "").strip(); qty = float(item.get("qty", 1))
            if not name:
                results.append({"query": name, "qty": qty, "found": False, "error": "空名称"})
                continue
            corrected, _ = _correct_search_query(name)
            candidates = _search_single(corrected, 12)
            if not candidates:
                candidates = _search_single(name, 12)
            best = None; best_score = 0
            for c in candidates:
                s = _qp_score(name, c, qty)
                if s > best_score:
                    best_score = s
                    best = c
            if best and best_score >= 50:
                st = round(best["sell_price"] * qty, 2); gt += st
                results.append({"found": True, "score": best_score, "query": name, "qty": qty,
                    "match_name": best["name"], "match_id": best["id"], "unit_price": best["sell_price"],
                    "subtotal": st, "stock": best.get("stock_qty", 0), "location": best.get("location", ""),
                    "spec": best.get("spec", ""), "unit": best.get("unit", ""), "category": best.get("category", "")})
            else:
                results.append({"found": False, "score": best_score, "query": name, "qty": qty,
                    "error": "未找到合适的匹配"})
        return _ok({"items": results, "grand_total": round(gt, 2), "item_count": len(results)})
    except Exception as e: return _err(str(e))

def format_quote(items: list) -> dict:
    try:
        db = get_db(); lines = []; total = 0.0; i = 1
        qt = "=" * 40 + "\n     老王五金店 - 报价单\n" + "=" * 40 + "\n\n"
        for item in items:
            nm = item.get("name", ""); sp = item.get("spec", ""); qty = item.get("qty", 1); pr = item.get("unit_price")
            if pr is None:
                rows = _search_single(nm, 1)
                r = rows[0] if rows else None
                if not r:
                    corrected_kw, _ = _correct_search_query(nm)
                    if corrected_kw and corrected_kw != nm:
                        rows = _search_single(corrected_kw, 1)
                        r = rows[0] if rows else None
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

def get_nearby_products(category: str, name: str, limit: int = 5) -> dict:
    try:
        db = get_db()
        r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category LIKE ? AND name LIKE ? ORDER BY name LIMIT ?", (f"%{category}%", f"%{name}%", limit)).fetchall()
        if not r:
            r = db.execute(f"SELECT {_SEARCH_COLS} FROM products WHERE category LIKE ? LIMIT ?", (f"%{category}%", limit)).fetchall()
        return _ok(_rows(r), total=len(r))
    except Exception as e: return _err(str(e))

@mcp.tool(description="查服务健康状态")
def health_check() -> dict:
    try:
        db = get_db()
        cnt = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        db_sz = os.path.getsize(DB_PATH); up = int(time.time() - START_TIME)
        h, m, s = up // 3600, (up % 3600) // 60, up % 60
        return _ok({"status": "healthy", "uptime": f"{h}h {m}m {s}s", "uptime_seconds": up,
            "db_size_bytes": db_sz, "db_size_kb": round(db_sz / 1024, 1), "record_count": cnt, "tools_count": 6,
            "requests_total": _request_count, "errors_total": _error_count,
            "never_say_no": True, "search_cache": _search_cache.stats()})
    except Exception as e: return _err(str(e))

# ─── 3 New Tools: Location Management ────────────────────────────────────────────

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

def nearby_stock(location_prefix: str) -> dict:
    try:
        prefix = location_prefix.strip()
        r = get_db().execute(f"SELECT {_SEARCH_COLS} FROM products WHERE location LIKE ? ORDER BY location", (f"{prefix}%",)).fetchall()
        return _ok(_rows(r), total=len(r), prefix=prefix)
    except Exception as e: return _err(str(e))

# ─── 2 New Tools: Vector Search ─────────────────────────────────────────────────

def semantic_search(keyword: str, limit: int = 10) -> dict:
    return _ok([], total=0, note="向量搜索已移除，请用 search_products")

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

def search_status() -> dict:
    try:
        db = get_db()
        total = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        return _ok({
            "total_products": total,
            "note": "向量搜索已移除",
        })
    except Exception as e:
        return _err(str(e))

# ─── 5 New Tools: Knowledge Base & Scenario Matching ──────────────────────────────

@mcp.tool(description="查安装知识（安装指南、产品用法、材质说明）")
def search_knowledge(query: str, limit: int = 5) -> dict:
    """Search hardware knowledge base."""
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

@mcp.tool(description="匹配场景（换水龙头、装修厨房等）")
def match_scenario(query: str) -> dict:
    """Identify which hardware scenario the user is describing."""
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

def forget_memory(key: str) -> dict:
    """Permanently remove a memory by its exact key."""
    try:
        db = get_db()
        db.execute("DELETE FROM memories WHERE key = ?", (key.strip(),))
        db.commit()
        return _ok({"deleted": True, "key": key})
    except Exception as e:
        return _err(str(e))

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

# ─── DingTalk App Custom REST Endpoints ──────────────────────────────────────

_APP_DB_INIT_LOCK = threading.Lock()
_APP_DB_INIT_DONE = False

def _ensure_app_db():
    global _APP_DB_INIT_DONE
    if _APP_DB_INIT_DONE:
        return
    with _APP_DB_INIT_LOCK:
        if _APP_DB_INIT_DONE:
            return
        conn = sqlite3.connect(APP_DB_PATH)
        conn.execute("CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY AUTOINCREMENT, barcode TEXT, qty INTEGER, price REAL, timestamp TEXT, synced INTEGER DEFAULT 0)")
        conn.execute("CREATE TABLE IF NOT EXISTS locations(barcode TEXT PRIMARY KEY, location TEXT, updated_at TEXT)")
        conn.commit()
        conn.close()
        _APP_DB_INIT_DONE = True

@mcp.custom_route("/api/sync", methods=["GET"])
async def api_sync(request: Request) -> JSONResponse:
    try:
        db = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM products ORDER BY id").fetchall()
        products = [dict(r) for r in rows]
        db.close()
        version = hashlib.sha256(_json.dumps(products, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
        return JSONResponse({"version": version, "data": products, "full_sync_required": False})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@mcp.custom_route("/api/agent", methods=["POST"])
async def api_agent(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        messages = body.get("messages", [])
        session_id = body.get("session_id", "")
        if not messages:
            return JSONResponse({"error": "messages required"}, status_code=400)
        last_msg = messages[-1]["content"] if messages else ""

        search_result = search_products(last_msg)
        products = search_result.get("data", [])

        kb_result = search_knowledge(last_msg)
        kb_items = kb_result.get("data", [])

        product_lines = []
        for p in products[:8]:
            name = p.get("name", "")
            price = p.get("sell_price", "")
            spec = p.get("spec", "")
            location = p.get("location", "")
            line = f"- {name}"
            if price:
                line += f" ¥{price}"
            if spec:
                line += f" ({spec})"
            if location:
                line += f" [{location}]"
            product_lines.append(line)

        kb_lines = []
        for k in kb_items[:3]:
            title = k.get("title", "")
            content = k.get("content", "")
            kline = f"- {title}"
            if content and len(str(content)) < 200:
                kline += f": {content}"
            kb_lines.append(kline)

        context_parts = []
        if product_lines:
            context_parts.append("搜到的商品：\n" + "\n".join(product_lines))
        if kb_lines:
            context_parts.append("相关知识：\n" + "\n".join(kb_lines))
        context = "\n\n".join(context_parts) if context_parts else "未找到相关商品或知识。"

        prompt = f"""你是五金店AI店员老王，有经验的老五金师傅。客户问什么你就直接答什么，用1-2句话自然回复，只给答案和价格，不要分点、不要编号、不要思考过程、不要问候套话。

客户问：{last_msg}

{context}"""

        import urllib.request as _ur
        llm_body = _json.dumps({
            "model": LLM_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.5,
            "max_tokens": 256
        }).encode()
        req = _ur.Request(
            LLM_API_URL,
            data=llm_body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {LLM_API_KEY}"
            }
        )
        resp = _ur.urlopen(req, timeout=30)
        resp_text = _json.loads(resp.read())["choices"][0]["message"]["content"].strip()

        return JSONResponse({"response": resp_text, "products": products, "session_id": session_id})
    except Exception as e:
        import traceback
        log = logging.getLogger(__name__)
        log.error(f"[agent] LLM call failed: {e}\n{traceback.format_exc()}")
        if products:
            names = [p.get("name", "") for p in products[:3]]
            fallback = f"找到 {len(products)} 个商品，例如：" + "、".join(names)
        else:
            fallback = "没找到相关商品"
        return JSONResponse({"response": fallback, "products": products, "session_id": session_id})

@mcp.custom_route("/api/sales/batch", methods=["POST"])
async def api_sales_batch(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        sales = body.get("sales", [])
        if not sales:
            return JSONResponse({"error": "sales required"}, status_code=400)
        _ensure_app_db()
        conn = sqlite3.connect(APP_DB_PATH)
        for s in sales:
            conn.execute(
                "INSERT INTO sales(barcode, qty, price, timestamp) VALUES (?,?,?,?)",
                (s.get("barcode", ""), s.get("qty", 1), s.get("price", 0.0), s.get("timestamp", ""))
            )
        conn.commit()
        conn.close()
        return JSONResponse({"success": True, "accepted": len(sales)})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@mcp.custom_route("/api/auth/exchange", methods=["POST"])
async def api_auth_exchange(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        auth_code = body.get("authCode", "")
        logging.getLogger(__name__).info(f"[auth] authCode received: {auth_code}")
        return JSONResponse({"userId": "test_user", "name": "测试用户", "avatar": ""})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@mcp.custom_route("/api/locations/batch", methods=["POST"])
async def api_locations_batch(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        updates = body.get("updates", [])
        if not updates:
            return JSONResponse({"error": "updates required"}, status_code=400)
        _ensure_app_db()
        conn = sqlite3.connect(APP_DB_PATH)
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        for u in updates:
            conn.execute(
                "INSERT OR REPLACE INTO locations(barcode, location, updated_at) VALUES (?,?,?)",
                (u.get("barcode", ""), u.get("location", ""), now)
            )
        conn.commit()
        conn.close()
        return JSONResponse({"success": True, "accepted": len(updates)})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ─── Starlette App with StaticFiles mount and CORS ───────────────────────────

_DINGTALK_DIST = os.path.join(os.path.dirname(__file__), "dingtalk-app", "dist")

def _make_starlette_app() -> Starlette:
    mcp_http = mcp.http_app(transport="streamable-http")
    routes = []
    if os.path.isdir(_DINGTALK_DIST):
        routes.append(
            Mount("/app", app=StaticFiles(directory=_DINGTALK_DIST, html=True), name="dingtalk")
        )
    routes.append(Mount("/", app=mcp_http))
    app = Starlette(routes=routes, lifespan=mcp_http.lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app

_APP = _make_starlette_app()

def main():
    _setup_logging()
    print("老王3.0 MCP Server 启动中...\n  初始化数据库...", file=sys.stderr)
    db_warmup()
    threading.Thread(target=_prewarm_cache, daemon=True).start()
    print("老王3.0 MCP Server ready — 五金店助手已启动", file=sys.stderr)
    logging.info("MCP Server started on :18766 with 6 tools")
    import uvicorn
    uvicorn.run(_APP, host="0.0.0.0", port=18766, lifespan="on", log_level="info")

def _setup_logging():
    log_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, "laowang3-mcp.log")
    fh = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=10*1024*1024, backupCount=5, encoding="utf-8"
    )
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter("[MCP] %(message)s"))
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    logger.addHandler(fh)
    logger.addHandler(sh)

if __name__ == "__main__":
    main()
