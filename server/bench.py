import httpx

c = httpx.Client(base_url="http://127.0.0.1:8080", timeout=20.0)
print("HEALTH:", c.get("/api/health").json())

tests = [
    ("这个产品设计", "fangan"),
    ("我对这种敷衍的态度很", "fangan"),
    ("老板刚发消息说，", "wmtqgs"),
    ("国庆假期我打算去", "xian"),
    ("别急，你", "xian"),
    ("刚起床拉开窗帘，觉得", "jintiantianqizhenhao"),
    ("我想买一块黑", "qkl"),
    ("明天中午一起去吃", "hg"),
    ("请帮我写一段代码，实现一个", "shurufa"),
    ("他今天真是全场最大的", "xyb"),
    ("世界就是一个巨大的", "ctbz"),
    ("这段关系提供了满满的", "qxjz"),
    ("下饭全靠这些", "dzzc"),
    ("最近沉迷玩", "hshwk"),
    ("今天周四，V我50", "fkxqs"),
    ("这只小猫真是可爱的", "hajimi"),
    ("穿这一身很有", "songchigan"),
]

c.post("/api/prefetch", json={"context": "测试"})

print("\n=== FUSED BENCHMARK (Qwen3-0.6B-Base + 193万 rime-ice + moegirl) ===")
for ctx, py in tests:
    r = c.post("/api/predict", json={"context": ctx, "pinyin": py, "top_k": 6}).json()
    cands = [x["text"] for x in r["candidates"]]
    print(f"[{r['latency_ms']:5.1f}ms | gpu={r['gpu_calls']}] {ctx} + {py} -> {cands}")
