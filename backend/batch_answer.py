"""질문 목록을 한 번에 돌려 답변과 근거 조항을 파일로 저장한다 (RunPod 켜 둔 동안만 실행하고 끄면 됨).

사용법:
  python batch_answer.py questions.txt results.md --base-url http://localhost:8000/v1 [--model 이름] [--api-key 키]

각 답변에 자동 점검 결과(한국어 여부, 재생성 여부, 근거 없는 인용)를 함께 기록한다.
"""

import argparse
import json
import time

from rag import (
    RETRY_NOTICE, TOP_K, Retriever, build_messages, check_citations, is_not_korean,
    stream_answer_openai,
)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("questions", help="한 줄에 질문 하나 (# 으로 시작하면 무시)")
    p.add_argument("output", help="결과 Markdown 파일")
    p.add_argument("--base-url", required=True)
    p.add_argument("--api-key", default="")
    p.add_argument("--model", default="")
    p.add_argument("--top-k", type=int, default=TOP_K)
    args = p.parse_args()

    with open(args.questions, encoding="utf-8") as f:
        questions = [q.strip() for q in f if q.strip() and not q.startswith("#")]

    retriever = Retriever()
    records = []
    for n, q in enumerate(questions, 1):
        hits = retriever.search(q, k=args.top_k)
        start = time.time()
        raw = "".join(
            stream_answer_openai(args.base_url, args.api_key, build_messages([], q, hits), args.model)
        )
        secs = time.time() - start
        retried = RETRY_NOTICE in raw
        answer = raw.split(RETRY_NOTICE)[-1]
        rec = {
            "question": q,
            "answer": answer,
            "seconds": round(secs, 1),
            "retried": retried,
            "repeat_stopped": "반복되어 생성을 중단" in answer,
            "not_korean": is_not_korean(answer),
            "bad_citations": check_citations(answer, hits),
            "sources": [h.citation for h in hits],
            "source_titles": [f"{h.chunk['title']} — {h.chunk['section_title']}" for h in hits],
        }
        records.append(rec)
        flags = "".join([" [재생성]" if retried else "", " [비한국어]" if rec["not_korean"] else "",
                         " [반복중단]" if rec["repeat_stopped"] else "",
                         f" [인용오류 {rec['bad_citations']}]" if rec["bad_citations"] else ""])
        print(f"[{n}/{len(questions)}] {secs:.1f}s  {q}{flags}")

    with open(args.output, "w", encoding="utf-8") as out:
        total = len(records)
        out.write("# 설계기준 챗봇 답변 검증\n\n")
        out.write(f"- 질문 수: {total}\n")
        out.write(f"- 평균 응답 시간: {sum(r['seconds'] for r in records) / total:.1f}초\n")
        out.write(f"- 한국어가 아닌 답변: {sum(r['not_korean'] for r in records)}개"
                  f" (자동 재생성 {sum(r['retried'] for r in records)}회)\n")
        out.write(f"- 반복 루프로 중단된 답변: {sum(r['repeat_stopped'] for r in records)}개\n")
        out.write(f"- 근거 없는 인용이 있는 답변: {sum(bool(r['bad_citations']) for r in records)}개\n\n---\n\n")
        for n, r in enumerate(records, 1):
            out.write(f"## {n}. {r['question']}\n\n{r['answer']}\n\n")
            if r["retried"] or r["not_korean"] or r["bad_citations"]:
                out.write("> 자동 점검: " + ", ".join(
                    x for x in [
                        "한국어 아님 → 재생성함" if r["retried"] else "",
                        "재생성 후에도 한국어 아님" if r["not_korean"] else "",
                        f"근거 없는 인용 {', '.join(r['bad_citations'])}" if r["bad_citations"] else "",
                    ] if x) + "\n\n")
            out.write(f"<details><summary>검색된 조항 ({r['seconds']}초)</summary>\n\n")
            for cite, title in zip(r["sources"], r["source_titles"]):
                out.write(f"- **{cite}** {title}\n")
            out.write("\n</details>\n\n- [ ] 정확함   - [ ] 수치 오류   - [ ] 근거 없음\n\n---\n\n")

    with open(args.output.rsplit(".", 1)[0] + ".jsonl", "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\n저장: {args.output}")


if __name__ == "__main__":
    main()
