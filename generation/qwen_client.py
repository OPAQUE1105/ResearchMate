"""真实请求须先消费授权。离线演示按原文匹配预写的中文释义，不按选择顺序猜测来源。"""
import json
from time import perf_counter

from core.config import DEMO_FILE, ROOT
from core.models import Evidence, GenerationRequest, GenerationResult, Paper, Task

SAMPLE = ROOT / "samples/papers/video-physics/video-physics-evidence.json"
NOTES = {
    "E-VIDPHYS-01": "PhysQ2QBench 以静止释放的自由落体为例，指出下落时间加倍时，下落距离应变为原来的四倍。",
    "E-VIDPHYS-02": "PhyWorldBench 区分语义对齐与物理一致性，前者检查描述与画面是否相符，后者判断动作是否符合现实物理规律。",
    "E-VIDPHYS-03": "VidPhysOracle 使用物理仿真产生的参考轨迹，评估模型生成的未来运动。",
}
COMPARISONS = {
    ("E-VIDPHYS-01", "E-VIDPHYS-02"): "自由落体的时间与距离关系提供了具体的物理检验标准。与描述和画面是否相符相比，这类检验更关注动作是否符合物理规律。",
    ("E-VIDPHYS-01", "E-VIDPHYS-03"): "评估生成视频时，可以检查自由落体的时间与距离关系，也可以将生成的运动与物理仿真的参考轨迹进行比较。",
    ("E-VIDPHYS-02", "E-VIDPHYS-03"): "PhyWorldBench 将物理一致性与语义对齐分开评估。VidPhysOracle 则以物理仿真轨迹为参照，检验模型生成的未来运动。",
}


def sample_task() -> Task:
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    data["papers"] = [Paper(**p) for p in data["papers"]]
    data["evidence"] = [Evidence(**e) for e in data["evidence"]]
    return Task(**data)


def generate(request: GenerationRequest) -> GenerationResult:
    if request.mode == "live":
        from generation.live import send
        return send(request)
    if request.mode != "mock":
        raise PermissionError("本版本仅支持本地模拟，未发送请求。")
    start = perf_counter()
    rows = json.loads(request.prompt.split("\n", 1)[1])
    def normalized(text):
        return " ".join(text.split())

    if request.kind == "summary" and len(rows) == 1:
        demo = json.loads(DEMO_FILE.read_text(encoding="utf-8"))
        if normalized(rows[0]["text"]) == normalized(demo["evidence"][0]["text"]):
            claim = {"claim": demo["drafts"][0]["claim"], "evidence_ids": list(request.evidence_ids)}
            return GenerationResult(request.request_id, json.dumps({"claims": [claim]}, ensure_ascii=False),
                                    round((perf_counter() - start) * 1000))

    originals = {normalized(e.text): e.evidence_id for e in sample_task().evidence}
    mapped = {originals.get(normalized(r["text"])): r["evidence_id"] for r in rows}
    if None in mapped or len(mapped) != len(rows):
        raise ValueError("这些摘录没有匹配的模拟稿，请改选演示证据或在下方手写综述观点。")
    keys = sorted(mapped)
    if request.kind == "summary":
        claims = [{"claim": "".join(NOTES[k] for k in keys), "evidence_ids": list(request.evidence_ids)}]
    else:
        pair = tuple(keys[:2])
        claims = [{"claim": COMPARISONS[pair], "evidence_ids": [mapped[k] for k in pair]}]
        for k in keys[2:]:
            claims.append({"claim": NOTES[k], "evidence_ids": [mapped[k]]})
    return GenerationResult(request.request_id, json.dumps({"claims": claims}, ensure_ascii=False),
                            round((perf_counter() - start) * 1000))
