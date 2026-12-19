"""运行 python -m generation.demo 即可离线复现 B 的样例。"""
import json
from dataclasses import asdict
from uuid import uuid4

from core.config import DATA_DIR
from generation.prompts import build_request
from generation.qwen_client import generate, sample_task
from generation.summary import parse_summary
from generation.synthesis import parse_synthesis


def generate_demo():
    task = sample_task()
    ids = tuple(e.evidence_id for e in task.evidence)
    for i in ids:
        req = build_request(task, "summary", (i,), model="mock", endpoint="local://mock")
        task.drafts.append(parse_summary(task, req, generate(req)))
    req = build_request(task, "synthesis", ids, model="mock", endpoint="local://mock")
    task.drafts.extend(parse_synthesis(task, req, generate(req)))
    return task


def main():
    task = generate_demo()
    print(f"{task.name}（本地模拟，待审核）")
    sources = {e.evidence_id: e for e in task.evidence}
    papers = {p.paper_id: p for p in task.papers}
    for draft in task.drafts:
        print("\n" + ("单篇摘要" if draft.kind == "summary" else "综述观点"), draft.claim)
        for key in draft.evidence_ids:
            e = sources[key]
            print(f"  [{key}] {papers[e.paper_id].title.split(':')[0]} 第 {e.page} 页")
            print(" ", e.text)
    path = DATA_DIR / "exports" / f"video-physics-mock-{uuid4().hex[:8]}.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(asdict(task), ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n已保存", path)


if __name__ == "__main__":
    main()
