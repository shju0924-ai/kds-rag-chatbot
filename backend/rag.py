"""설계기준 RAG: BM25 검색 + RunPod 오픈소스 모델(OpenAI 호환 서버) 답변 생성."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from rank_bm25 import BM25Okapi

DATA_DIR = Path(__file__).resolve().parent / "data"
CHUNKS_PATH = DATA_DIR / "chunks.jsonl"

TOP_K = 8

SYSTEM_PROMPT = """당신은 대한민국 철도 설계기준(KDS 47) 전문 검색 도우미입니다.
사용자 질문에 대해, 함께 제공되는 <excerpts> 안의 설계기준 발췌문만 근거로 답하세요.

규칙:
- 반드시 한국어로만 답하세요. 중국어·영어 문장을 쓰지 마세요.
- 근거로 쓴 발췌문의 [출처: ...] 태그에서 'KDS 코드 조항번호' 부분을 그대로 복사해
  주장 끝에 대괄호로 표시하세요. 태그에 없는 코드나 조항 번호를 만들어 내지 마세요.
- 같은 문장을 반복하지 마세요.
- 수치·기준값(두께, 기울기, 안전율, 간격 등)은 발췌문의 값을 그대로 옮기고 단위를 빠뜨리지 마세요.
- 표는 '| 칸 | 칸 |' 한 줄이 한 행입니다. 질문한 항목이 있는 행을 찾아 그 행의 값만 쓰세요.
  병합된 칸은 같은 값이 반복되어 있습니다.
- 조건이 붙은 값(예: 속도등급, 지상/지하, 고속/일반)은 조건까지 함께 쓰세요.
- 발췌문에 근거가 없으면 추측하지 말고 "제공된 설계기준에서 해당 내용을 찾지 못했습니다"라고 답하세요.
- 여러 기준이 서로 다르게 규정하면 구분해서 정리하세요.
- 설계 실무자가 바로 쓸 수 있게 간결하게 답하세요."""

KOREAN_REMINDER = "위 발췌문만 근거로, 반드시 한국어로 답하세요."


_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣.]+")
_HANGUL_RE = re.compile(r"[가-힣]")


def tokenize(text: str) -> list[str]:
    """형태소 분석기 없이 쓰는 한국어 토크나이저: 어절 + 한글 2-gram."""
    tokens = []
    for word in _TOKEN_RE.findall(text.lower()):
        word = word.strip(".")
        if not word:
            continue
        tokens.append(word)
        if _HANGUL_RE.search(word) and len(word) > 2:
            tokens.extend(word[i:i + 2] for i in range(len(word) - 1))
    return tokens


@dataclass
class Hit:
    chunk: dict
    score: float

    @property
    def citation(self) -> str:
        return f"{self.chunk['code']} {self.chunk['section']}".strip()


class Retriever:
    def __init__(self, path: str | Path = CHUNKS_PATH):
        with open(path, encoding="utf-8") as f:
            self.chunks = [json.loads(line) for line in f]
        # 조항 제목은 내용을 가장 잘 요약하므로 4배 가중한다.
        corpus = [
            tokenize(f"{c['title']} " + f"{c['section_title']} " * 4 + c["text"])
            for c in self.chunks
        ]
        self.bm25 = BM25Okapi(corpus)

    @property
    def fields(self) -> list[str]:
        return sorted({c["field"] for c in self.chunks})

    def search(self, query: str, k: int = TOP_K, fields: list[str] | None = None) -> list[Hit]:
        scores = self.bm25.get_scores(tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        hits = []
        for i in order:
            if scores[i] <= 0:
                break
            if fields and self.chunks[i]["field"] not in fields:
                continue
            hits.append(Hit(self.chunks[i], float(scores[i])))
            if len(hits) == k:
                break
        return hits


def format_excerpts(hits: list[Hit]) -> str:
    parts = []
    for n, h in enumerate(hits, 1):
        c = h.chunk
        parts.append(
            f'<excerpt index="{n}">\n[출처: {h.citation} | {c["title"]} > {c["section_title"]} '
            f'(KDS {c["version"]})]\n{c["text"]}\n</excerpt>'
        )
    return "<excerpts>\n" + "\n".join(parts) + "\n</excerpts>"


def build_messages(history: list[dict], question: str, hits: list[Hit]) -> list[dict]:
    """이전 대화(질문/답변 텍스트)에 이번 질문 + 검색 결과를 붙인다."""
    user_turn = f"{format_excerpts(hits)}\n\n질문: {question}\n\n{KOREAN_REMINDER}"
    return history + [{"role": "user", "content": user_turn}]


_HAN_RE = re.compile(r"[一-鿿]")
_CITE_RE = re.compile(r"KDS\s*(\d{2})\s*(\d{2})\s*(\d{2})(?:\s*([\d.]*\d))?")


def is_not_korean(text: str) -> bool:
    """중국어 등으로 답했는지 판별한다 (본문 속 한자 몇 글자는 허용)."""
    han = len(_HAN_RE.findall(text))
    hangul = len(_HANGUL_RE.findall(text))
    return han >= 15 and han > hangul * 0.2


def check_citations(answer: str, hits: list[Hit]) -> list[str]:
    """답변의 [KDS ...] 인용 중 검색된 발췌문에 근거가 없는 것을 돌려준다."""
    cited = {(h.chunk["code"], h.chunk["section"]) for h in hits}
    corpus = " ".join(h.chunk["text"] for h in hits)
    corpus_codes = {f"KDS {a} {b} {c}" for a, b, c, _ in _CITE_RE.findall(corpus)}
    bad = []
    for a, b, c, sec in _CITE_RE.findall(answer):
        code = f"KDS {a} {b} {c}"
        if sec:
            ok = any(code == cc and (sec == cs or sec.startswith(cs + ".")) for cc, cs in cited)
        else:
            ok = any(code == cc for cc, _ in cited) or code in corpus_codes
        if not ok and code not in corpus_codes:
            bad.append(f"{code} {sec}".strip())
    return sorted(set(bad))


RETRY_NOTICE = "\n\n---\n_(한국어가 아닌 답변이 나와 다시 생성했습니다)_\n\n"
STRICT_KOREAN = "\n\nAnswer ONLY in Korean (한국어). 중국어(中文)로 답하면 안 됩니다. 첫 글자부터 한국어로 쓰세요."


def _is_repeating(lines: list[str]) -> bool:
    """마지막 몇 줄이 같은 문장의 반복인지 (작은 모델의 반복 루프 감지)."""
    tail = [re.sub(r"^\s*\d+\.\s*", "", ln).strip() for ln in lines[-4:] if ln.strip()]
    return len(tail) >= 3 and len(set(tail)) == 1


def stream_answer_openai(base_url: str, api_key: str, messages: list[dict], model: str = ""):
    """OpenAI 호환 서버(RunPod의 vLLM/Ollama 등)로 답변을 스트리밍한다. 텍스트 조각을 yield 한다.

    작은 오픈소스 모델의 흔한 실패 두 가지를 막는다.
    - 중국어로 답함: 한국어 지시를 강화한 새 요청으로 최대 2번 다시 생성한다.
    - 같은 문장 반복 루프: 반복이 감지되면 그 자리에서 생성을 멈춘다.
    """
    from openai import OpenAI

    client = OpenAI(base_url=base_url, api_key=api_key or "EMPTY")
    if not model:
        model = client.models.list().data[0].id  # 서버에 올라간 모델 하나를 그대로 사용

    for attempt in range(3):
        chat = [{"role": "system", "content": SYSTEM_PROMPT}] + messages
        if attempt > 0:  # 이전 (중국어) 답변은 넣지 않고 지시만 강화한 새 요청
            chat[-1] = {**chat[-1], "content": chat[-1]["content"] + STRICT_KOREAN}
        stream = client.chat.completions.create(
            model=model, messages=chat, max_tokens=2048, stream=True,
            temperature=0.1 + 0.2 * attempt, frequency_penalty=0.3,
        )
        collected, line_buf, lines = [], "", []
        for event in stream:
            if not (event.choices and event.choices[0].delta.content):
                continue
            piece = event.choices[0].delta.content
            collected.append(piece)
            yield piece
            line_buf += piece
            if "\n" in line_buf:
                *done, line_buf = line_buf.split("\n")
                lines.extend(done)
                if _is_repeating(lines):
                    stream.close()
                    yield "\n\n_(같은 문장이 반복되어 생성을 중단했습니다)_"
                    break
        if attempt < 2 and is_not_korean("".join(collected)):
            yield RETRY_NOTICE
            continue
        break
