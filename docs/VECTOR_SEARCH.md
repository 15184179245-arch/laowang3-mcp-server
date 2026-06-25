# FTS5 + Vector Hybrid Search — Research & Implementation Plan

> 老王3.0 hardware store AI assistant: adding semantic search to the 7-layer degradation chain.

## 1. Executive Summary

**Problem**: The current 7-layer search chain (exact → LIKE → FTS5 → pinyin → initials → category → jieba) handles keyword matching, typos, and pinyin well, but fails on **semantic intent**. A query like "需要固定东西到墙上" (need to fix things to wall) returns nothing because it contains zero product keywords, even though `膨胀螺栓` (expansion bolt) is the perfect match.

**Solution**: Add an **8th layer — vector/semantic search** — using `sqlite-vec` for vector storage + `BAAI/bge-small-zh-v1.5` embeddings via `fastembed`. Combine FTS5 BM25 scores and vector cosine similarity via **Reciprocal Rank Fusion (RRF)**.

**Recommendation**: **sqlite-vec + fastembed** — zero additional cost, already installable, works offline, <10ms per query after warmup.

---

## 2. Evaluated Vector Storage Options

### 2.1 sqlite-vec (RECOMMENDED) ⭐

| Aspect | Detail |
|--------|--------|
| **Status** | v0.1.9 already installed (`pip3 install sqlite-vec`) |
| **How it works** | SQLite extension (`vec0` virtual table) with KNN search via `MATCH` operator |
| **Integration** | Native SQLite — single database, same connection as FTS5, no separate process |
| **Query** | `SELECT rowid, distance FROM vec_items WHERE embedding MATCH ? AND k=10` |
| **Distance** | Cosine, L2, or inner product (configurable per table) |
| **Index** | IVF-style approximate KNN for large datasets; exact for small |
| **Limits** | Requires extension loading (`enable_load_extension`), not available in all SQLite builds |
| **Performance** | ~1ms for 15 products; ~10ms for 10K products |
| **Disk** | ~12KB overhead per 1K vectors at 512-dim |

**Pros**:
- Native SQLite integration — single file, single connection
- No separate service or process
- Supports transactional updates together with product data
- v0.1.9 is already installed and proven working
- SQLAlchemy-friendly (compatible with existing patterns)

**Cons**:
- Requires `conn.enable_load_extension(True)` — some hosted SQLite disallows this
- Relatively new project (v0.1.x), API may change
- No built-in ONNX/sentence-transformer integration (embeddings generated externally)

### 2.2 NumPy BLOB + Brute Force Cosine Similarity

| Aspect | Detail |
|--------|--------|
| **How it works** | Store embeddings as `BLOB` (np.float32 bytes) in a SQLite table; load all → compute cosine sim in numpy |
| **Complexity** | Trivial — no extensions, no dependencies beyond numpy (already installed) |
| **Performance** | O(n) per query: ~0.1ms for 15 products, ~30ms for 10K, ~300ms for 100K |
| **Memory** | Loads all vectors into memory per query (mitigate with process-wide cache) |

**Pros**:
- Zero new dependencies (numpy already installed)
- Total control over similarity computation
- Dead simple — 50 lines of Python

**Cons**:
- O(n) scan — doesn't scale beyond ~10K products
- Not indexable — every query is a full table scan
- Requires loading all vectors into memory on each query (or process-wide cache)
- Manual SQL management (no built-in MATCH operator)

**Bottom line**: Fine for 15 products; recommend upgrading to sqlite-vec before 500+ products.

### 2.3 ChromaDB

| Aspect | Detail |
|--------|--------|
| **Status** | v1.1.1 already installed (dependency of `crewai`) |
| **How it works** | Separate vector database (runs in-process or as server) with SQLite metadata backend |
| **Embeddings** | Built-in `ONNXMiniLM_L6_V2` (already downloaded at ~79MB) |
| **Integration** | Separate API from existing SQLite; needs sync logic |
| **Weight** | Heavy: brings grpcio, kubernetes, opentelemetry, posthog, uvicorn |

**Pros**:
- Already installed
- Rich API (metadata filtering, collection management)
- Built-in embedding function (ONNX-based, no torch needed)

**Cons**:
- **Heavy**: 50+ dependencies including grpcio, kubernetes, opentelemetry
- Separate database from wujin.db — sync complexity
- Startup time: ~2-3 seconds for ChromaDB initialization
- Posthog telemetry by default (privacy concern for offline use)
- Overkill for 15-500 products

### 2.4 FAISS

| Aspect | Detail |
|--------|--------|
| **Status** | Not installed (`pip3 install faiss-cpu` needed) |
| **How it works** | Dedicated vector similarity search library (C++ backend, Python bindings) |
| **Performance** | Fastest option — sub-millisecond even at 1M+ vectors |
| **Storage** | Separate index file (`.faiss`) — not integrated with SQLite |

**Pros**:
- Blazing fast — best-in-class ANN search
- Rich index types (IVF, HNSW, PQ)
- Industry standard for large-scale vector search

**Cons**:
- Separate index — needs sync with SQLite product data
- No built-in persistence management (manual save/load)
- Not installed — adds ~20MB download
- Overkill for hardware store scale (15-5K products)

---

## 3. Evaluated Embedding Models

### 3.1 Comparison Matrix

| Model | Dim | Size | Chinese Quality | Speed (CPU) | Source |
|-------|-----|------|-----------------|-------------|--------|
| **BAAI/bge-small-zh-v1.5** ⭐ | 512 | ~33MB | **Excellent** | Fast | HuggingFace |
| jinaai/jina-embeddings-v2-base-zh | 768 | ~560MB | Excellent | Slow | HuggingFace |
| all-MiniLM-L6-v2 (ONNX/Chroma) | 384 | ~79MB | Poor-Fair | Fast | Chroma |
| paraphrase-multilingual-MiniLM-L12-v2 | 384 | ~420MB | Good | Medium | HuggingFace |
| intfloat/multilingual-e5-large | 1024 | ~1.3GB | Excellent | Very Slow | HuggingFace |
| MiMo API (OpenAI-compatible) | varies | N/A | Varies | N/A (API) | MiMo |

### 3.2 Recommended: BAAI/bge-small-zh-v1.5 ⭐

**Why**:
- **Chinese-optimized**: Trained specifically for Chinese text retrieval
- **Small & fast**: ~33MB model, 512-dim embeddings, ~20ms per batch on CPU
- **Byte-level tokenizer**: Handles Chinese characters naturally (no word segmentation needed)
- **MIT license**: Free for commercial use
- **fastembed compatible**: Works with ONNX runtime (no torch needed)

**Loading**: `TextEmbedding('BAAI/bge-small-zh-v1.5')` via `fastembed` (~21s first load for download, ~0.5s subsequent from cache)

### 3.3 Alternative: jina-embeddings-v2-base-zh

**Best for**: Scenarios requiring maximum Chinese understanding quality.
**Drawback**: ~560MB model, ~100ms per batch on CPU — too heavy for <50ms latency target.

### 3.4 Alternative: MiMo API

**Best for**: Scenarios where latency is not critical (<500ms acceptable) and internet is available.
**Drawback**: Requires internet, adds API latency, potential cost at scale.

### 3.5 Semantic Search Quality Demo

Query: `"需要固定东西到墙上"` (need to fix things to wall)

| Product | BGE-small-zh Similarity |
|---------|------------------------|
| M10膨胀螺栓 | 0.5533 ✅ |
| 明装五孔插座 | 0.4782 |
| 生料带 | 0.3576 |
| BV铜芯电线 | 0.3152 |
| 不锈钢弯头 | 0.2874 |

The embedding model correctly identifies `膨胀螺栓` as the most relevant product for the semantic query, despite no keyword overlap.

---

## 4. Hybrid Search Algorithm Design

### 4.1 Architecture

```
User Query ("需要固定东西到墙上")
        │
        ├──► [FTS5 Branch] ──► BM25 scores ──┐
        │                                     │
        ├──► [Vector Branch] ──► Cosine sim ──┤
        │     │                               │
        │     └── Embed query via BGE model   │
        │                                     │
        └──► [RRF Fusion] ◄───────────────────┘
                    │
                    ▼
            Ranked Results
```

### 4.2 Reciprocal Rank Fusion (RRF)

RRF combines multiple ranking signals without requiring score normalization:

```
RRF(doc) = 1 / (60 + rank_fts(doc)) + 1 / (60 + rank_vec(doc))
```

Where:
- `rank_fts(doc)` = rank position from FTS5 BM25 search (1 = best)
- `rank_vec(doc)` = rank position from vector cosine similarity (1 = closest)
- `60` = constant k (standard RRF value)

**Why RRF over weighted average**:
- BM25 scores and cosine similarity have different distributions
- RRF only needs ranks, not raw scores
- Robust to outliers in either signal
- Well-studied in information retrieval literature

### 4.3 Decision Logic

The hybrid search should NOT always run — use a decision gate:

| Condition | Strategy |
|-----------|----------|
| FTS5 top-1 BM25 score > 20 | FTS5-only (keyword match is strong) |
| FTS5 returns no results | Vector-only (semantic fallback) |
| FTS5 top-1 BM25 < 20 | Hybrid (RRF fusion) |
| Empty query | Return empty (fast path) |

**Rationale**: When a query has exact keyword matches (e.g., "不锈钢弯头"), FTS5 BM25 already gives perfect results. Vector search adds value primarily for:
- Semantic queries with no keyword overlap ("固定到墙上")
- Misspellings that FTS5 handles poorly
- Fuzzy/ambiguous descriptions ("接水管的东西")

### 4.4 Integration into the 7-Layer Chain

The vector search layer should be inserted **between FTS5 (layer 3) and pinyin (layer 4)**, or added as a **parallel branch** that enriches results rather than replacing the chain:

```
Enhanced 8-layer chain:

  L1: Exact match ────────────────────── fast path
  L2: LIKE fuzzy ─────────────────────── fast path
  L3: FTS5 full-text ─────────────────── fast path
  L4: VECTOR SEARCH (NEW) ◄───────────── semantic path
  L5: Pinyin full
  L6: Pinyin initials
  L7: Category fallback
  L8: jieba token search
```

**For production**, the vector layer should run **in parallel** with FTS5 and merge results via RRF, adding only the model inference latency (~10-20ms) to the total response time.

---

## 5. Implementation Plan

### 5.1 Database Changes

```sql
-- New table for vector embeddings (using sqlite-vec)
CREATE VIRTUAL TABLE product_vectors USING vec0(
    product_id INTEGER PRIMARY KEY,
    embedding float[512]  -- 512-dim for BAAI/bge-small-zh-v1.5
);
```

**Note**: sqlite-vec's `vec0` table is contentless — it only stores `rowid` + `embedding`. The `product_id` maps to `products.id`. This is by design: vectors are stored separately from product data, avoiding bloat on the main table.

### 5.2 Code Changes to mcp_server.py

1. **Add imports**:
   ```python
   import sqlite_vec
   from fastembed import TextEmbedding
   import numpy as np
   ```

2. **Add warmup in `db_warmup()`**:
   ```python
   # Load sqlite-vec extension
   conn.enable_load_extension(True)
   sqlite_vec.load(conn)
   conn.enable_load_extension(False)
   
   # Initialize embedding model (lazy load)
   # Global singleton loaded once at module import
   ```

3. **Add embedding generation**:
   - Generate embeddings for all products on first run (or when new products are added)
   - Store in `product_vectors` virtual table
   - Update on product INSERT/UPDATE via triggers

4. **Add hybrid search function**:
   ```python
   def _hybrid_search(query: str, limit: int = 10) -> list[dict]:
       """
       Run FTS5 and vector search in parallel, fuse via RRF.
       Returns merged ranked results.
       """
   ```

5. **Modify `_search_single()`**:
   - Add vector search as layer 4 (between FTS5 and pinyin)
   - Or integrate via parallel RRF fusion

### 5.3 Startup / Warmup Sequence

```
Module import:
  1. Load embedding model (fastembed) ─── ~500ms (cached) or ~21s (first download)
  2. Load sqlite-vec extension ────────── ~1ms
  3. Generate missing embeddings ──────── ~50ms for 15 products
  
Per query:
  1. Embed query ──────────────────────── ~10-20ms
  2. sqlite-vec KNN search ────────────── ~1ms
  3. FTS5 search ──────────────────────── ~1ms
  4. RRF fusion ───────────────────────── ~0.1ms
  ──────────────────────────────────────
  Total added latency: ~12-22ms
```

### 5.4 Latency Budget

| Operation | Current | With Vector Search |
|-----------|---------|-------------------|
| FTS5 search | ~1ms | ~1ms |
| Pinyin/computed search | ~2ms | ~2ms |
| Total chain (worst case) | ~30ms | ~42-52ms |
| **Vector embedding (query)** | N/A | **~10-20ms** |
| **Vector KNN query** | N/A | **~1-2ms** |
| **RRF fusion** | N/A | **~0.1ms** |

**Target met?** ✅ Yes — estimated ~12-22ms added, well under the 50ms budget.

### 5.5 File Changes Summary

| File | Change |
|------|--------|
| `requirements.txt` | Add `fastembed>=0.8` (sqlite-vec already installed) |
| `src/mcp_server.py` | Add vector search layer + RRF fusion |
| `data/wujin.db` | Add `product_vectors` vec0 table (via migration) |
| `tests/test_vector_search.py` | Add hybrid search tests (this prototype) |

---

## 6. Scalability Considerations

### 6.1 Product Count vs. Performance

| Products | sqlite-vec Query | Embedding (batch) | Notes |
|----------|-----------------|-------------------|-------|
| 15 (current) | ~1ms | ~20ms | Brute force is fine |
| 1,000 | ~3ms | ~100ms | sqlite-vec IVF still fine |
| 10,000 | ~10ms | ~500ms | Consider incremental embedding |
| 100,000 | ~50ms | ~5s | May need FAISS or dedicated ANN |

### 6.2 Memory Considerations

- **Embedding model**: BGE-small-zh = ~150MB RAM (ONNX runtime overhead) + ~33MB model weights
- **Vectors in memory**: 512 floats × 4 bytes × N products → 2KB per product
- **Total for 15 products**: essentially zero (<1MB extra)
- **Total for 10K products**: ~20MB for vectors, fine on 4GB server

### 6.3 Model Update Strategy

- Embeddings should be regenerated when:
  - The embedding model is upgraded
  - Product data changes (name, spec, description)
- Use triggers or a `updated_at` timestamp to track stale embeddings
- Regenerate in background batch (not on critical query path)

---

## 7. Risk Assessment

| Risk | Impact | Likelihood | Mitigation |
|------|--------|------------|------------|
| sqlite-vec API breaking changes | Medium | Low (v0.1.9 is stable) | Pin version, test upgrade |
| Model download failure (no internet) | High | Medium (first deploy) | Bundle model file, cache locally |
| Chinese quality insufficient for BGE-small | Medium | Low | Fallback to jina-embeddings-v2-base-zh |
| Embedding dimension mismatch | High | Low | Validate dim at startup |
| sqlite-vec extension not loadable | High | Low | Fallback to numpy BLOB approach |

---

## 8. Final Recommendation

### Use sqlite-vec + fastembed + BAAI/bge-small-zh-v1.5 ⭐

**Rationale**:

1. **sqlite-vec** over BLOB/FAISS/Chroma:
   - Already installed, native SQLite integration
   - Single database file — no sync complexity
   - Fast enough for 15-10K products
   - Indexed search (not O(n) like BLOB approach)

2. **BAAI/bge-small-zh-v1.5** over other models:
   - Chinese-optimized, small footprint (~33MB, 512-dim)
   - Runs on CPU with ONNX runtime (no torch needed)
   - ~10-20ms inference time on 2-core server
   - MIT license

3. **RRF fusion** over weighted average:
   - No score normalization needed
   - Robust to distribution differences between BM25 and cosine similarity
   - Well-proven in information retrieval research

### Implementation Priority

| Step | Effort | Impact |
|------|--------|--------|
| 1. Add `product_vectors` vec0 table | 1 day | Foundation |
| 2. Generate & store embeddings | 1 day | Enables semantic search |
| 3. Implement RRF fusion | 1 day | Core hybrid algorithm |
| 4. Integrate into `_search_single()` | 0.5 day | User-facing feature |
| 5. Add tests | 0.5 day | Quality assurance |
| **Total** | **3-4 days** | |

---

## Appendix: Current Environment

```
Python:    3.10.12
SQLite:    3.37.2
sqlite-vec: 0.1.9 (installed)
fastembed:  0.8.0 (installed)
numpy:      2.2.6 (installed)
RAM:        3.8GB total, ~1.5GB available
CPU:        2 cores
Disk:       ~5.9GB free
Existing deps: chromadb 1.1.1, openai 2.41.1, onnxruntime 1.23.2
```
