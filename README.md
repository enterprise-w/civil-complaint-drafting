# 소장 작성 도우미 (civil-complaint-drafting)

빌려준 돈, 물건값, 일한 대가, 보증금을 받지 못해 변호사 없이 소송하려는 분을 위한 AI 스킬입니다.

가진 자료(계약서 사진, 문자 캡처, 이체 내역 등)를 AI에 올리고 「소장 써 줘」라고 말하면 세 가지를 만들어 줍니다.

- 법원 양식에 맞춘 **소장 초안**
- 번호를 붙인 **증거 사본**
- 어디에 어떻게 내는지 알려 주는 **제출 안내**

![가상 사건으로 만든 결과물 예시](docs/images/결과물.png)

*가상 사건으로 만든 예시입니다.*

## 무엇을 해 주나요

- **소장(Word·PDF):** 민사소송규칙의 양식(A4, 여백, 12pt 글자, 1.5줄 간격)에 맞춰 만듭니다.
- **증거 사본:** 「갑 제1호증_차용증.pdf」처럼 번호와 제목을 붙입니다. 누운 사진을 바로 세우고, 긴 캡처를 쪽으로 나누고, 사건과 관계없는 내용은 물어본 뒤 가립니다.
- **계산:** 이자와 지연손해금을 계산합니다. 일부만 돌려받았으면 그 돈을 법에 따라 이자부터 채운 뒤 남은 돈을 구합니다.
- **증거 정리표와 제출 안내:** 낼 법원, 인지액, 전자소송으로 내는 순서, 낸 뒤의 일정을 알려 줍니다.
- **지어내지 않습니다:** 모르는 곳은 소장에 【확인】으로 표시하고 묻습니다. 표시가 하나라도 남아 있으면 제출본을 만들지 않습니다.
- **소송 말고 다른 길:** 답변 끝에 법원 조정을 소개합니다. 계약에서 생긴 분쟁이면 중재(민사중재원의 온라인 서면 중재)도 함께 소개합니다.

**다루는 사건:** 대여금, 매매대금, 용역대금, 보증금 반환, 손해배상처럼 돈을 달라는 민사 소송.

**하지 않는 일:**
- 지급명령·가압류 신청서, 답변서, 형사 고소장을 쓰는 일
- 법원에 대신 내 주는 일

## 어디서 쓸 수 있나요

| AI | 쓸 수 있는 정도 | 넣는 법 |
|---|---|---|
| **Claude 앱** (claude.ai 웹·데스크톱) | 모든 기능 | 저장소 주소로 추가하거나 zip 올리기 |
| **Codex** (ChatGPT 데스크톱 앱) | 모든 기능. 가림과 발췌 그림에는 도구 설치가 필요할 수 있습니다 | AI에게 한 문장으로 부탁 |
| **Antigravity** (Google) | 모든 기능. 가림과 발췌 그림에는 도구 설치가 필요할 수 있습니다 | AI에게 한 문장으로 부탁 |

셋 모두 가상 사건으로 소장 검토본과 증거 사본까지 만들어 보았습니다.

결과의 질은 고른 AI 모델에 따라 달라집니다. 앱에서 고를 수 있는 가장 높은 모델과 추론 수준을 쓰세요. 어느 모델을 쓰든 소장의 금액, 날짜, 이름, 주소는 내기 전에 직접 자료와 맞춰 보세요.

메뉴 이름은 화면 언어를 한국어로 했을 때의 표기입니다. 화면이 영어이면 괄호 안의 영어 표기를 찾으세요. 서비스가 화면을 바꾸면 이름이 조금 다를 수 있습니다.

## 시작하기: Claude 앱 (가장 쉬운 방법)

1. [claude.ai](https://claude.ai)에 가입합니다. 무료 요금제에서도 쓸 수 있다고 안내되어 있지만, 안 되면 유료 요금제(Pro)가 필요할 수 있습니다.
2. **설정 → 기능**(Settings → Capabilities)에서 **코드 실행 및 파일 생성**(Code execution and file creation)을 켭니다. 새 화면에서는 **파일 생성 및 편집**(Create and edit files)이라고 나옵니다.
3. 스킬을 넣습니다. 두 방법 가운데 하나를 고르세요.
   - **주소로 추가:**
     1. 왼쪽 사이드바에서 **플러그인**(Plugins)을 누릅니다. 예전 화면에서는 **사용자 정의**(Customize)입니다.
     2. **추가**(Add)를 누르고 마켓플레이스 추가(Add marketplace)를 고릅니다.
     3. `enterprise-w/civil-complaint-drafting`를 넣습니다.
     4. 목록에 나온 `civil-complaint-drafting`을 설치합니다.
   - **파일로 올리기:**
     1. [릴리스 페이지](https://github.com/enterprise-w/civil-complaint-drafting/releases/latest)에서 `civil-complaint-drafting.zip`을 받습니다. 압축은 풀지 않습니다.
     2. **플러그인** 화면의 **내 스킬**에서 **추가**를 누르고, 스킬 업로드(Upload a skill)를 골라 zip을 올립니다.
4. 새 대화를 열고 자료를 올린 뒤 이렇게 말합니다.

> 친구에게 빌려준 2천만 원을 못 받았어. 소장 써 줘.

회사·학교 계정(Team·Enterprise)은 관리자가 코드 실행과 스킬을 허용해 두어야 합니다.

스킬이 쓰였는지 궁금하면 「방금 어떤 스킬을 썼어?」라고 물어보세요.

## 시작하기: Codex

Codex는 ChatGPT 데스크톱 앱 안에 있습니다. 내 컴퓨터의 폴더에서 일하는 AI입니다.

1. ChatGPT 데스크톱 앱(macOS, Windows)을 설치하고 ChatGPT 계정으로 로그인합니다. 요금제에 따라 Codex를 쓸 수 있는 양이 다를 수 있습니다(OpenAI는 Plus 이상을 권합니다).
2. 바탕화면 등에 새 폴더(예: `소장 작성`)를 만들고, 계약서 사진이나 캡처 같은 자료를 넣어 둡니다.
3. 앱 사이드바에서 **Codex**를 고르고 그 폴더를 엽니다.
4. 아래 문장을 붙여 넣어 스킬을 설치합니다. 허용할지 묻는 창이 뜨면 허용합니다.

> https://github.com/enterprise-w/civil-complaint-drafting 의 civil-complaint-drafting 플러그인을 설치해 줘.

5. 새 대화에서 부탁합니다.

> 이 폴더에 있는 자료를 봐 줘. 친구에게 빌려준 2천만 원을 못 받았어. 소장 써 줘.

만든 파일은 답변에 붙은 링크로 열 수 있습니다.

## 시작하기: Antigravity

Antigravity는 Google의 AI 앱입니다. 개인 Google 계정으로 무료로 쓸 수 있습니다(주마다 사용량 한도가 있습니다).

1. Antigravity 앱을 설치하고 Google 계정으로 로그인합니다.
2. 새 폴더(예: `소장 작성`)를 만들어 자료를 넣고, 앱에서 그 폴더를 작업 폴더로 엽니다.
3. 아래 문장을 붙여 넣어 스킬을 설치합니다.

> https://github.com/enterprise-w/civil-complaint-drafting 의 플러그인을 agy로 설치해 줘.

4. 새 대화에서 부탁합니다.

> 이 폴더에 있는 자료를 봐 줘. 친구에게 빌려준 2천만 원을 못 받았어. 소장 써 줘.

만든 소장과 증거 묶음은 그 폴더에 생깁니다.

## Codex·Antigravity에서 알아 둘 것

- 두 앱은 내 컴퓨터에서 프로그램을 돌리므로 파이썬 3이 있어야 합니다. 없다는 말이 나오면 AI에게 「파이썬을 설치해 줘」라고 부탁하세요.
- 관계없는 거래를 가리거나 소장에 증거 그림을 넣으려면 Pillow라는 도구가 더 필요합니다. AI가 도구가 없다고 하면 「필요한 도구를 설치해 줘」라고 답하면 됩니다. 도구가 없을 때 가려야 할 증거는 가리지 않은 채로 내보내지 않습니다.
- 소장 PDF는 LibreOffice가 있을 때만 만들어집니다. 없으면 Word 파일(DOCX)을 그대로 내거나, Word에서 PDF로 저장하세요.

## 개발자용

```bash
# Claude Code
/plugin marketplace add enterprise-w/civil-complaint-drafting
/plugin install civil-complaint-drafting@civil-complaint

# OpenAI Codex
codex plugin marketplace add enterprise-w/civil-complaint-drafting
codex plugin add civil-complaint-drafting@civil-complaint

# Google Antigravity
agy plugin install https://github.com/enterprise-w/civil-complaint-drafting

# 그 밖의 코딩용 AI(Cursor, Gemini CLI 등). Node.js 필요
npx skills add enterprise-w/civil-complaint-drafting
```

- 파이썬 3.9 이상이면 따로 설치할 것 없이 돌아갑니다.
- Pillow가 있으면 가림과 발췌 그림을, LibreOffice가 있으면 PDF 변환을 합니다.
- 자세한 구성은 [스킬 설명서](skills/civil-complaint-drafting/README.md)에 있습니다.
- 릴리스용 zip은 `python3 tools/make_zip.py`로 만듭니다.
- 설정 파일은 두 군데입니다. `.claude-plugin/`은 Claude·Codex·ChatGPT가 읽고, 맨 위 `plugin.json`은 Antigravity가 읽습니다. 새 판을 낼 때는 두 `plugin.json`의 `version`을 함께 올립니다. 버전을 올려야 이미 설치한 사람에게 새 판으로 인식됩니다.
- `SKILL.md` 본문은 24,000바이트 아래로 둡니다. Antigravity는 그 뒤를 읽지 않습니다. `tools/make_zip.py`가 넘으면 알려 줍니다.

## 그 밖의 AI

- **Gemini 앱:** 릴리스의 zip을 컴퓨터의 [gemini.google.com](https://gemini.google.com)에서 **맞춤설정 → 스킬 → 만들기 → 업로드**(Customize → Skills → Create → Upload)로 올릴 수 있습니다(18세 이상). 다만 프로그램이 돌지 않아 소장 글만 받고 Word 파일과 증거 사본은 나오지 않을 수 있습니다.
- **ChatGPT 채팅:** 회사·학교 계정(Business·Enterprise·Edu)만 관리자가 이 저장소를 가져오거나 zip을 올릴 수 있습니다. 개인 요금제에는 아직 공식 방법이 없습니다.

## 따라 해 보기

실제 자료 없이 결과를 먼저 보고 싶으면 [가상 사건 예제](examples/대여금/)를 써 보세요. 자료 다섯 개를 올리고 안내된 문장을 붙여 넣으면 됩니다.

## 개인정보

- 올린 자료는 쓰시는 AI 서비스의 약관에 따라 처리됩니다. 이 스킬은 인터넷에 연결하지 않으므로, 만든 사람에게 전달되는 것은 없습니다.
- AI 서비스 설정에서 대화를 모델 학습에 쓰지 않도록 끌 수 있습니다. 실제 사건 자료를 올리기 전에 확인하세요.
- 주민등록번호는 묻지도 소장에 넣지도 않습니다. 전자소송 화면에 직접 입력합니다.
- 증거 원본(계약서, 대화 기록)은 지우지 말고 보관하세요. 법원이 원본을 내라고 할 수 있습니다.

## 꼭 알아 두세요

- **초안입니다.** 사실관계, 금액, 법원, 인용한 조문은 내기 전에 직접 확인하고, 본인 이름으로 직접 내세요.
- **법률 자문이 아닙니다.** 사건이 복잡하거나 금액이 크면 변호사나 대한법률구조공단(국번 없이 132)에 상담하세요.
- 자격 없는 사람이 대가를 받고 다른 사람의 소장을 써 주는 데 쓰지 마세요(변호사법 제109조 제1호).
- 조문과 재판예규는 2026. 12. 17. 현행으로 확인했습니다.

## 라이선스

MIT. 스킬에 함께 담은 pypdf, typing_extensions, Noto Serif KR 글자 윤곽은 각자의 라이선스를 따릅니다([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
