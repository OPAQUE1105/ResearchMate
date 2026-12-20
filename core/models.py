"""A–D 共享的数据定义。字段约束与版本规则见 docs/README.md。"""

from dataclasses import dataclass, field
from typing import Literal

Mode = Literal["mock", "live"]
Kind = Literal["summary", "synthesis"]
ConsentStatus = Literal["pending", "allowed", "denied", "revoked", "consumed"]


@dataclass(frozen=True)
class Metadata:
    """外部检索结果，尚未加入任务。"""

    title: str
    author: str
    year: int | None = None
    doi: str | None = None
    venue: str | None = None
    url: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None


@dataclass(frozen=True, kw_only=True)
class Paper(Metadata):
    """任务中的文献。pdf_path 是相对项目根目录的托管路径。"""

    paper_id: str
    version: int = 1
    pdf_path: str | None = None
    sha256: str | None = None


@dataclass(frozen=True)
class Evidence:
    """PDF 物理页从 1 开始。摘要证据的 page 为 None。"""

    evidence_id: str
    paper_id: str
    paper_version: int
    page: int | None
    text: str
    source: Literal["pdf", "abstract"] = "pdf"


@dataclass(frozen=True)
class ClaimCheck:
    """中英观点及其实际依据。支持程度只能由人核对。"""

    text: str
    english: str
    evidence_ids: tuple[str, ...]
    support: Literal["pending", "full", "partial", "none"] = "pending"


@dataclass(frozen=True)
class Draft:
    """一个可独立审核的观点。evidence_ids 对应当前任务内的原文。"""

    draft_id: str
    version: int
    claim: str
    evidence_ids: tuple[str, ...]
    status: Literal["pending", "approved", "rejected"] = "pending"
    kind: Kind = "synthesis"
    origin: Literal["manual", "mock", "live"] = "manual"
    english: str = ""
    checks: tuple[ClaimCheck, ...] = ()
    required_papers: tuple[str, ...] = ()


@dataclass(frozen=True)
class GenerationRequest:
    """预览与发送共用一个请求。prompt 为完整待发文本，不含密钥。"""

    task_id: str
    request_id: str
    kind: Literal["summary", "synthesis", "overview", "search"]
    mode: Mode
    model: str
    prompt: str
    evidence_ids: tuple[str, ...]
    endpoint: str
    max_tokens: int | None
    reading_input: str = ""
    writing_intent: str = ""
    include_context: bool = True
    required_papers: tuple[str, ...] = ()
    purpose: str = ""
    draft_id: str = ""
    draft_version: int = 0


@dataclass(frozen=True)
class Consent:
    """一次请求的授权记录。request_hash 绑定请求内容与来源版本。"""

    task_id: str
    request_id: str
    request_hash: str
    status: ConsentStatus = "pending"
    purpose: str = ""
    model: str = ""
    endpoint: str = ""
    outcome: str = ""


@dataclass(frozen=True)
class Approval:
    """逐条批准或最终批准。最终批准时两个 draft 字段均为 None。"""

    task_id: str
    snapshot_hash: str
    draft_id: str | None = None
    draft_version: int | None = None


@dataclass(frozen=True)
class GenerationResult:
    """模型原始响应与实验指标。未返回的数据保留 None。"""

    request_id: str
    text: str
    elapsed_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_cny: float | None = None


@dataclass(frozen=True)
class Overview:
    note_id: str
    paper_id: str
    paper_version: int
    text: str
    assisted: bool = False


@dataclass
class Task:
    """一次研究任务的完整快照。revision 用于避免旧页面覆盖新状态。"""

    task_id: str
    name: str
    mode: Mode = "mock"
    revision: int = 0
    papers: list[Paper] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    drafts: list[Draft] = field(default_factory=list)
    consents: list[Consent] = field(default_factory=list)
    approvals: list[Approval] = field(default_factory=list)
    overviews: list[Overview] = field(default_factory=list)
