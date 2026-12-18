# rag-labkit-ko

[English](../README.md) | 한국어

[rag-labkit](https://github.com/MumuKim0212/rag-labkit)의 계약에 맞춰 만든 한국어 PDF 문서 RAG의 기준 구현이자, 그 시스템을 labkit의 여덟 단계 실험 절차로 돌리기 위한 프로젝트 템플릿이다.
베이스라인을 먼저 세우고, 노이즈를 재고, 실험 카드 하나에 변경 하나만 담고, test 분할은 마지막에 한 번만 연다.

**사례:** 금융 PDF 23개에 적용해 test에서 완전히 맞은 답변 비율을 0.620에서 0.797로 올렸다. 과정, 실패 원인, 한계는 [사례 글](case-study.md)에 있다.

labkit은 실험이 믿을 만하게 유지되도록 하지만 시스템을 만들어 주지는 않는다.
이 저장소에서는 그 labkit이 측정하는 시스템을 제작했다. 
모든 호출의 비용을 labkit 형식으로 기록하고 검색 후보 목록을 남겨 대리 지표를 계산할 수 있게 한다.
청크 ID는 실행마다 같고 낡은 인덱스는 거부한다.
파이프라인은 하나(추출, 청크, BM25 또는 하이브리드 검색, 모델 호출 한 번의 답변, 판정)이고 그 부품을 설정으로 바꿔 가며 실험한다.
임의의 파이프라인을 조립하는 프레임워크가 아니며, 실행하려면 labkit이 필요하다.

이 문서는 저장소 루트의 `README.md`를 옮긴 것이다. 내용이 어긋나면 영어 `README.md`가 기준이다.

## 구성 요소

| 부분 | 모듈 | 하는 일 |
|---|---|---|
| PDF 추출 | `labkit_ko.pdfparse`, `glyphmaps` | 페이지 텍스트를 labkit의 JSONL로 쓴다. 선택 사항으로 글리프 간격이 단어 경계로 보이는 곳에 공백을 넣고, 사용자 정의 영역 문자를 글리프 맵으로 바꾸고, 표를 Markdown으로 옮긴다 |
| 인덱스 | `labkit_ko.index`, `chunking`, `pagefilter` | 페이지 경계를 넘지 않는 청크에 실행마다 같은 ID를 붙인다. 본문이 아닌 페이지(목차, 질문 목록, 출처 목록)는 규칙으로 뺀다. 인덱스 키마다 폴더를 따로 두고 낡은 인덱스는 거부한다 |
| 검색 | `labkit_ko.system`, `tokenizers`, `fusion`, `embeddings` | kiwi 토큰(또는 내용어만)으로 BM25 검색을 하고 BM25와 `gemini-embedding-2`를 (가중) RRF로 합친 하이브리드 검색도 한다 |
| 답변 | `labkit_ko.system`, `prompts/` | 모델 호출 한 번으로 `{answerable, answer, sources}`를 받는다. 출처 번호는 코드가 파일과 페이지로 바꾼다. 컨텍스트로 답할 수 없으면 답변을 거절한다 |
| 판정 | `labkit_ko.judge` | 골든 항목의 참조 답과 근거에 비춰 0~2점으로 채점한다. 답변 모델과는 다른 모델을 쓴다 |
| 골든셋 초안 | `labkit_ko.drafting`, `qagen`, `qafilter` | AutoRAG의 프롬프트와 필터로 청크에서 질문과 답 초안을 만들고 사람이 검토하도록 분류한다. 어떤 초안도 버리지 않는다 |
| 비교 | `labkit_ko.pairs` | 두 설정의 반복 실행을 모든 조합으로 짝지어 점수 변화를 판정만 바뀐 것과 답이 바뀐 것으로 나눈다 |
| 모델 | `labkit_ko.providers` | 일시 오류를 다시 시도하는 Gemini 어댑터와, 테스트용 가짜 모델 |

AutoRAG(레거시)에서 가져온 코드와 프롬프트, 그리고 바꾼 내용은 `third_party/autorag/README.md`에 있다.

## 설치

Python 3.13.

```sh
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # Windows. 다른 OS는 .venv/bin/pip
cp .env.example .env                              # 그다음 GEMINI_API_KEY를 채운다
.venv/Scripts/python -m pytest -q                 # API 호출 없음: 합성 코퍼스와 가짜 모델
```

## 과제 실행

작업 절차는 `docs/WORKFLOW.md`에 있고, 단계마다 `docs/steps/`에 파일이 하나씩 있다. 코딩 에이전트는 `CLAUDE.md`에서 시작한다. 줄이면 다음과 같다.

```sh
python -m labkit_ko.pdfparse corpus/raw corpus/pages.jsonl          # src를 PYTHONPATH에 넣고
python -m labkit_ko.index --config configs/baseline.yaml            # 설정이 가리키는 인덱스를 만든다
labkit run --config configs/baseline.yaml --split dev --limit 1     # 스모크 테스트. labkit show로 읽어 본다
labkit run --config configs/baseline.yaml --split dev
labkit grade --experiment dev_000_baseline
labkit evaluate --experiment dev_000_baseline --with-runs
labkit compare dev_000_baseline dev_001_change
python -m labkit_ko.pairs --a dev_000_baseline dev_000_baseline_r2 --b dev_001_change dev_001_change_r2
```

`labkit status`는 현재 단계를, `labkit check`는 그 단계의 완료 기준을 보여 준다. 되돌릴 수 없는 규칙(test 분할은 한 번만 연다, 골든 질문은 인덱스에 넣지 않는다, 실행에 쓴 입력은 고치지 않는다)은 `CLAUDE.md`에 있다.

| 경로 | 내용 |
|---|---|
| `src/labkit_ko/` | 위의 시스템, 판정자, 인덱스, 도구 |
| `configs/` | `baseline.yaml`(자리표시 값이라 과제마다 정한다), `pricing.yaml` |
| `prompts/` | 답변과 판정 프롬프트. 버전마다 파일 하나 |
| `docs/` | 작업 절차, 브랜치 규칙, 단계별 파일, 한국어 README, 시험 실행 사례 글 |
| `report/`, `experiments/`, `golden/`, `results/` | 빈 템플릿과 README. 과제가 로컬에서 채운다 |
| `tests/` | 합성 한국어 PDF와 가짜 모델. 네트워크를 쓰지 않는다 |

## 시험 운영 (2026년 12월)

한국어 금융 정책 PDF 23개로 템플릿을 처음부터 끝까지 돌려 봤다. 문서, 골든셋, 결과, 기록은 공개하지 않는다. 아래 수치는 그때 측정한 값이고, 과정은 [사례 글](case-study.md)에 요약했다.

- 골든셋: 197개 항목. 모델이 만든 초안을 바탕으로 에이전트가 쓰고 사람이 검토했다. dev 118개, test 79개(답할 수 있는 질문 68개, 문서로는 답할 수 없는 질문 11개). 답변 모델은 `gemini-3.5-flash-lite`, 판정 모델은 `gemini-3.6-flash`.
- dev에서 실험 카드 10개를 돌렸다. 채택한 것: 본문이 아닌 페이지를 인덱스에서 빼기, kiwi 내용어 토큰, 답변 프롬프트 수정 세 번(템플릿의 빈칸 값과 비슷하지만 다른 경우에는 답을 거절하고, 적힌 규칙이 물은 경우를 다루면 답한다), BM25와 `gemini-embedding-2`를 RRF로 합친 하이브리드 검색. 채택하지 않은 것: k 늘리기, 가중 RRF. 채택한 것 중에는 미리 정한 기준에 못 미쳤는데 이유를 적고 채택한 것도 있다(하이브리드 검색 포함).
- test 분할은 최종 설정을 정한 뒤 시스템마다 한 번씩만 돌렸다.

| | 베이스라인 (BM25, 첫 프롬프트) | 최종 설정 |
|---|---|---|
| 완전히 맞은 답변 비율 | 0.620 | 0.797 |
| 평균 점수 (0~1) | 0.658 | 0.835 |
| 답할 수 없는 질문에 답한 수 (11개 중) | 1 | 0 |
| 답할 수 있는 질문에 답을 거절한 수 (68개 중) | 17 | 8 |
| 질문당 답변 비용 | 1.00배 | 1.12배 |
| p90 지연 시간 | 1.11초 | 1.48초 |

test 79문항을 짝지어 비교하면 17개가 나아졌고, 2개가 나빠졌고, 60개는 같았다. 평균 차이는 +0.177, 95% 신뢰구간은 [+0.089, +0.272]다. 완전히 맞은 비율은 test에서 0.18 올랐고 dev에서는 0.22~0.24 올랐다. 설정을 dev에서 골랐으니 test에서 오름폭이 작은 것은 예상한 대로다. 시험 운영 전체에 모델 호출 7,579번, 약 3.95달러가 들었다.

## 라이선스

[MIT License](../LICENSE). AutoRAG에서 가져온 코드와 프롬프트는 Apache License 2.0을 그대로 따른다([third_party/autorag/LICENSE](../third_party/autorag/LICENSE)).
