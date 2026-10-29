"""철도 설계기준(KDS 47) RAG 챗봇 API — uvicorn main:app --reload --port 8000

답변은 RunPod의 오픈소스 모델(vLLM 등 OpenAI 호환 서버)로만 생성한다.
서버 주소는 backend/.env 의 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 에 두고 브라우저로 내보내지 않는다.
"""

import json
import os
from typing import Literal

import openai
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from rag import RETRY_NOTICE, TOP_K, Hit, Retriever, build_messages, check_citations, stream_answer_openai

load_dotenv()

app = FastAPI(title="KDS 47 설계기준 RAG API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

retriever = Retriever()


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(TOP_K, ge=1, le=20)
    fields: list[str] = []


class ChatRequest(SearchRequest):
    history: list[Turn] = []


def _llm_ready() -> bool:
    return bool(os.environ.get("LLM_BASE_URL"))


def _source(h: Hit) -> dict:
    c = h.chunk
    return {
        "citation": h.citation,
        "code": c["code"],
        "title": c["title"],
        "version": c["version"],
        "field": c["field"],
        "section": c["section"],
        "section_title": c["section_title"],
        "text": c["text"],
        "score": round(h.score, 2),
    }


def _search(req: SearchRequest, history: list[Turn] | None = None) -> list[Hit]:
    # 후속 질문("그럼 일반철도는?")도 잘 찾도록 직전 질문을 검색어에 함께 넣는다.
    prev = [t.content for t in (history or []) if t.role == "user"][-1:]
    return retriever.search(" ".join(prev + [req.query]), k=req.top_k, fields=req.fields or None)


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@app.get("/api/health")
def health():
    return {"status": "ok", "chunks": len(retriever.chunks), "llm_ready": _llm_ready()}


@app.get("/api/config")
def config():
    return {"fields": retriever.fields, "top_k": TOP_K, "llm_ready": _llm_ready()}


@app.post("/api/search")
def search(req: SearchRequest):
    return {"sources": [_source(h) for h in _search(req)]}


@app.post("/api/chat")
def chat(req: ChatRequest):
    hits = _search(req, req.history)
    history = [t.model_dump() for t in req.history]

    def events():
        yield _sse({"type": "sources", "sources": [_source(h) for h in hits]})
        if not _llm_ready():
            yield _sse({"type": "error", "message": "RunPod 모델 서버가 설정되지 않았습니다. backend/.env 의 LLM_BASE_URL 을 확인하세요."})
            return

        answer = []
        try:
            for piece in stream_answer_openai(
                os.environ["LLM_BASE_URL"], os.environ.get("LLM_API_KEY", ""),
                build_messages(history, req.query, hits), os.environ.get("LLM_MODEL", ""),
            ):
                if piece == RETRY_NOTICE:  # 한국어가 아니어서 다시 생성: 화면의 답변을 비운다
                    answer = []
                    yield _sse({"type": "reset", "notice": "한국어가 아닌 답변이 나와 다시 생성합니다."})
                    continue
                answer.append(piece)
                yield _sse({"type": "token", "text": piece})
        except openai.APIConnectionError:
            yield _sse({"type": "error", "message": "RunPod 모델 서버에 연결할 수 없습니다. Pod과 SSH 터널이 켜져 있는지 확인하세요."})
            return
        except openai.APIStatusError as e:
            yield _sse({"type": "error", "message": f"모델 서버 오류 ({e.status_code}): {e.message}"})
            return

        yield _sse({"type": "done", "bad_citations": check_citations("".join(answer), hits)})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
