# 철도 설계기준(KDS 47) RAG 챗봇

KDS 47 철도 설계기준 HWP 원문 65개를 조항 단위로 색인합니다. 질문과 관련된 조항을 찾아
RunPod에서 돌리는 오픈소스 모델(Qwen2.5 등)이 출처(`[KDS 코드 조항]`)를 붙여 답합니다.

- **백엔드:** FastAPI. 검색, 답변 스트리밍(SSE), 인용 점검을 맡습니다.
- **프론트엔드:** React + Vite + TypeScript. 채팅 화면입니다.

## 구성

```
backend/
  main.py          FastAPI 앱 (/api/health, /api/config, /api/search, /api/chat)
  rag.py           BM25 검색, 프롬프트, RunPod 모델 호출, 한국어·반복·인용 점검
  hwp_parser.py    HWP 5.0 바이너리에서 본문·표(행/열 복원)·수식 추출 (한글 프로그램 불필요)
  build_index.py   조항 번호(1.1, 4.2.3 …)로 문서를 나눠 data/chunks.jsonl 생성
  batch_answer.py  질문 목록을 한 번에 돌려 답변·근거를 파일로 저장 (검증용)
  data/hwp/        원본 HWP 65개
  data/chunks.jsonl 검색 색인
  .env.example     설정 예시
frontend/
  src/App.tsx      채팅 화면
  src/api.ts       API 호출, SSE 스트림 읽기
  src/components/  설정 사이드바, 참고 조항 목록
questions.txt      검증 질문 50개
results/           검증 결과 (회차별 답변, report.md)
```

## 실행

처음 한 번만 패키지를 설치합니다.

```bash
pip install -r backend/requirements.txt
```

```bash
npm install --prefix frontend
```

### 1. 백엔드 실행

`backend/.env.example`을 `backend/.env`로 복사한 뒤 RunPod 모델 서버 주소(`LLM_BASE_URL`)를 채웁니다.
주소가 비어 있거나 서버가 꺼져 있으면 답변 대신 안내 문구와 관련 조항 검색 결과만 표시됩니다.

```bash
python -m uvicorn main:app --app-dir backend --port 8000 --reload
```

### 2. 프론트엔드 실행 (다른 터미널)

```bash
npm run dev --prefix frontend
```

브라우저에서 http://localhost:5173 을 엽니다. 개발 서버가 `/api` 요청을 백엔드(8000)로 넘겨줍니다.

## 답변 생성

답변은 RunPod의 오픈소스 모델로만 만듭니다. 서버 주소는 `backend/.env`에 두고 브라우저로 보내지 않습니다.

| 설정 | 설명 |
|---|---|
| `LLM_BASE_URL` | OpenAI 호환 서버 주소 (vLLM 등). 예: `http://localhost:8001/v1` |
| `LLM_API_KEY` | 서버에 키를 걸었을 때만 |
| `LLM_MODEL` | 비우면 서버에 올라간 첫 모델 사용 |

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | 상태, 색인된 청크 수, 모델 서버 설정 여부 |
| GET | `/api/config` | 분야 목록, 기본 검색 개수, 모델 서버 설정 여부 |
| POST | `/api/search` | `{query, top_k, fields}` → 관련 조항 목록 |
| POST | `/api/chat` | `{query, history, fields, top_k}` → SSE 스트림 |

`/api/chat` 스트림 이벤트는 아래 순서로 옵니다.
1. `sources`: 참고 조항
2. `token`: 답변 조각 (여러 번)
3. `done`: 끝. 근거 없는 인용 목록 `bad_citations`를 함께 보냄

중간에 `reset`(중국어 답변이라 다시 생성함)이나 `error`가 올 수 있습니다.
자세한 형식은 백엔드 실행 후 http://localhost:8000/docs 에서 볼 수 있습니다.

## RunPod으로 답변 생성 → 검증 → 종료

1. RunPod GPU Pod에서 vLLM 서버를 띄웁니다. 아래 명령의 모델은 A5000 24GB에서 확인한 것입니다.
   ```bash
   vllm serve Qwen/Qwen2.5-14B-Instruct-AWQ --served-model-name qwen2.5-14b --max-model-len 16384 --port 8000
   ```
2. 내 PC에서 SSH 터널을 엽니다. 백엔드가 8000을 쓰므로 로컬은 8001로 연결합니다.
   ```bash
   ssh -N -L 8001:localhost:8000 root@<IP> -p <PORT> -i ~/.ssh/id_ed25519
   ```
3. `backend/.env`에 `LLM_BASE_URL=http://localhost:8001/v1`을 넣고, 화면에서 질문하거나 일괄 검증을 돌립니다.
   ```bash
   python backend/batch_answer.py questions.txt results/round4.md --base-url http://localhost:8001/v1
   ```
4. 결과 파일이 남으면 Pod을 종료합니다.

## 색인 다시 만들기

HWP 파일을 바꾸거나 추가했을 때만 실행하면 됩니다.

```bash
python backend/build_index.py
```

## 참고

- 검증 결과와 수정 내역은 [results/report.md](results/report.md)에 있습니다.
- 그림 속 글자는 추출되지 않습니다. 수식은 HWP 수식 스크립트 형태(예: `{50,000} over {R}`)로 들어갑니다.
- 최종 확인은 반드시 설계기준 원문으로 하세요.
