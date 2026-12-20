from core.models import Draft, GenerationRequest, GenerationResult, Task
from generation.summary import parse_claims


def parse_synthesis(task: Task, request: GenerationRequest, result: GenerationResult, *, omitted=None) -> list[Draft]:
    return parse_claims(task, request, result, "synthesis", omitted=omitted)
