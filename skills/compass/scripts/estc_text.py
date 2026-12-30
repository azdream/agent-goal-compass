"""화면 문구 번역(한국어 원문 -> 영어, 일본어)과 언어 고르기.

원문을 그대로 키로 쓴다. 번역이 없으면 한국어가 나온다. 판정 모델에 보내는 문장은 여기서 다루지 않는다(기준을 한국어로 보정했다).
언어: 환경변수 COMPASS_LANG > 프로젝트 설정 lang > 공용 설정 lang > auto(목표나 요청의 글자 > 시스템 언어 > 영어).
"""
import json
import os
import re
from pathlib import Path

from estc_names import env, shared_file, state_dir

LANGS = ("ko", "en", "ja")
NAMES = {"ko": "한국어", "en": "English", "ja": "日本語"}
LANG = "ko"

TEXT = {
    # 판정
    "방향 맞음": ("On course", "方向は合っています"),
    "방향 확인 필요": ("Check course", "方向の確認が必要"),
    "방향 이탈": ("Off course", "方向から外れています"),
    "Compass 비활성": ("Compass inactive", "Compass 無効"),
    "(목표 미설정)": ("(no goal set)", "(目標未設定)"),
    "경계": ("borderline", "境界"),
    "요청 모호": ("unclear request", "依頼があいまい"),
    "목표 무관": ("unrelated to goal", "目標と無関係"),
    "목표와 충돌": ("conflicts with goal", "目標と矛盾"),
    "범위 확장": ("widens scope", "範囲の拡大"),
    "수치가 경계에 있습니다. 요청을 조금 더 구체화해 주세요.":
        ("The scores are borderline. Make the request a little more specific.", "スコアが境界にあります。依頼をもう少し具体的にしてください。"),
    "대상, 동작, 기대 결과를 구체화해 주세요.":
        ("Say what to change, how, and what result you expect.", "対象、動作、期待する結果を具体的にしてください。"),
    "True North와 무관합니다. 목표를 바꾸려는 것이면 `/compass:goal <새 목표>`로 다시 등록하세요.":
        ("This is unrelated to your True North. If you mean to change the goal, set it again with `/compass:goal <new goal>`.",
         "True North と無関係です。目標を変える場合は `/compass:goal <新しい目標>` で登録し直してください。"),
    "True North와 충돌합니다. 의도한 변경인지 확인해 주세요.":
        ("This conflicts with your True North. Confirm that you intend the change.", "True North と矛盾します。意図した変更か確認してください。"),
    "목표 범위를 넓히는 요청입니다. 범위 확장을 승인하거나 목표를 갱신하세요.":
        ("This widens the scope of the goal. Approve the wider scope or update the goal.", "目標の範囲を広げる依頼です。範囲の拡大を承認するか、目標を更新してください。"),
    "방향은 맞고 표현만 모호합니다. 대화에서 대상과 동작이 하나로 분명하면 이해한 내용을 한 줄로 밝히고 진행하고, 아니면 물어보세요.":
        ("The direction is right; only the wording is unclear. If the conversation makes the target and action unambiguous, state your reading in one line and proceed. Otherwise ask.",
         "方向は合っていて、表現だけがあいまいです。会話から対象と動作が一つに決まるなら、理解した内容を一行で示して進め、そうでなければ質問してください。"),
    "방향 {d:.2f} · 부합도 {a:.2f}": ("direction {d:.2f} · fit {a:.2f}", "方向 {d:.2f} · 適合度 {a:.2f}"),
    "판정 {by}": ("judged by {by}", "判定 {by}"),
    # 줄 이름
    "보완": ("Fix", "補足"), "원인": ("Cause", "原因"), "맥락": ("Context", "文脈"), "모델 경고": ("Model warning", "モデル警告"),
    "맥락 경고": ("Context warning", "文脈の警告"), "이미지": ("Image", "画像"), "카드": ("Card", "カード"),
    "목표 위치": ("Goal location", "目標の場所"), "안내": ("Note", "案内"),
    "상위 폴더 {p}": ("parent folder {p}", "上位フォルダー {p}"),
    # 카드
    "사유: {r}": ("Reason: {r}", "理由: {r}"),
    "목표 안의 작업": ("within the goal", "目標の範囲内の作業"),
    "북쪽에서 {n}°": ("{n}° off north", "北から {n}°"),
    "항로 고정": ("COURSE SET", "針路固定"),
    "목표: {g}": ("Goal: {g}", "目標: {g}"),
    "북쪽을 가리키는 나침반": ("Compass pointing north", "北を指すコンパス"),
    "북쪽에서 {n}도 벗어난 나침반": ("Compass pointing {n} degrees off north", "北から {n} 度ずれたコンパス"),
    "바늘이 없는 나침반": ("Compass without a needle", "針のないコンパス"),
    "Compass 판정: {h}": ("Compass verdict: {h}", "Compass の判定: {h}"),
    "새 목표": ("New goal", "新しい目標"),
    "목표 바꾸기": ("Change goal", "目標を変更"),
    "등록한 목표 카드와 목표 바꾸기 입력칸": ("Card with the goal you set and a field to change it", "登録した目標のカードと変更用の入力欄"),
    "지금 목표와 같습니다. 새 목표로 고쳐 주세요.": ("That's the current goal. Edit it first.", "現在の目標と同じです。新しい目標に書き換えてください。"),
    "새 목표를 입력해 주세요.": ("Enter a new goal.", "新しい目標を入力してください。"),
    # 판정하지 못한 이유
    "True North 미설정: 먼저 `/compass:goal <목표>`로 등록하세요":
        ("No True North set: set one first with `/compass:goal <goal>`", "True North 未設定: 先に `/compass:goal <目標>` で登録してください"),
    "키 없음(각자 발급: {url}, 등록 방법: estc.py setup)":
        ("No key (get your own: {url}, how to add it: estc.py setup)", "キーなし(各自で発行: {url}、登録方法: estc.py setup)"),
    "Jev 연결 실패: {e}": ("Couldn't reach Jev: {e}", "Jev に接続できません: {e}"),
    " (재시도 {n}회 후)": (" (after {n} retries)", " ({n} 回再試行後)"),
    "Jev 응답 형식 불일치: {e}": ("Unexpected Jev response: {e}", "Jev の応答形式が一致しません: {e}"),
    "{by} 판정 실패: {e}": ("{by} couldn't judge: {e}", "{by} の判定に失敗: {e}"),
    "{by} 응답 형식 불일치: {e}": ("Unexpected {by} response: {e}", "{by} の応答形式が一致しません: {e}"),
    "curl을 찾을 수 없음": ("curl not found", "curl が見つかりません"),
    "curl 종료 코드 {c}: {e}": ("curl exit code {c}: {e}", "curl の終了コード {c}: {e}"),
    "claude 명령을 찾을 수 없음": ("claude command not found", "claude コマンドが見つかりません"),
    "{n}초 안에 응답하지 않음": ("no response within {n} seconds", "{n} 秒以内に応答がありません"),
    "claude 실행 실패({e})": ("couldn't run claude ({e})", "claude を実行できません({e})"),
    "종료 코드 {c}: {e}": ("exit code {c}: {e}", "終了コード {c}: {e}"),
    "출력 없음": ("no output", "出力なし"),
    "응답 모델 {m}은 보정 기준 {c}과 다릅니다. 임계값이 이 버전에서 보정되지 않았습니다. 평소 요청 몇 건으로 판정이 유지되는지 확인한 뒤 "
    "`estc.py config set calibrated_model {m}`로 받아들이거나, `estc.py config set model {c}`로 고정하세요":
        ("Response model {m} differs from the calibrated {c}, so the thresholds aren't calibrated for it. Check a few usual requests, then accept it with "
         "`estc.py config set calibrated_model {m}` or pin the old one with `estc.py config set model {c}`",
         "応答モデル {m} は較正基準の {c} と異なり、しきい値はこのバージョンで較正されていません。普段の依頼を数件確認してから "
         "`estc.py config set calibrated_model {m}` で受け入れるか、`estc.py config set model {c}` で固定してください"),
    # 맥락 줄
    "지난 작업 정리({at}) · ": ("last work summary ({at}) · ", "前回の作業まとめ({at}) · "),
    "작업 스크립트 없음 (소스 모드: {o})": ("no work script (source mode: {o})", "作業スクリプトなし (ソースモード: {o})"),
    " · 비밀값 마스킹 {n}건": (" · {n} secrets masked", " · 秘密の値を {n} 件マスク"),
    "{p} ({s}장면, 진행 중 {i})": ("{p} ({s} scenes, {i} in progress)", "{p} ({s} シーン、進行中 {i})"),
    "{p} (문서)": ("{p} (document)", "{p} (文書)"),
    "{p} (문서, 최근 변경)": ("{p} (document, recently changed)", "{p} (文書、最近変更)"),
    " · {n}자 · 소스 모드: {o}": (" · {n} characters · source mode: {o}", " · {n} 文字 · ソースモード: {o}"),
    "자동 탐색": ("auto", "自動検出"), "명령줄": ("command line", "コマンドライン"), "프로젝트 설정": ("project config", "プロジェクト設定"), "끔": ("off", "オフ"),
    "--prompt가 비어 있습니다.": ("--prompt is empty.", "--prompt が空です。"),
    "{p}: JSON 형식 오류. 파일을 고치거나 삭제하세요": ("{p}: invalid JSON. Fix or delete the file", "{p}: JSON の形式エラー。ファイルを直すか削除してください"),
    "{p}: JSON 객체여야 합니다": ("{p}: must be a JSON object", "{p}: JSON オブジェクトである必要があります"),
    "맥락 파일은 프로젝트 폴더 안에 있어야 합니다: {p}": ("Context files must be inside the project folder: {p}", "文脈ファイルはプロジェクトフォルダー内に置いてください: {p}"),
    "비밀·상태 파일은 맥락으로 보낼 수 없습니다: {p}": ("Secret and state files can't be sent as context: {p}", "秘密ファイルと状態ファイルは文脈として送れません: {p}"),
    "파일이 없습니다: {p}": ("File not found: {p}", "ファイルがありません: {p}"),
    "파일이 너무 큽니다({n}바이트 > {m}): {p}": ("File is too large ({n} bytes > {m}): {p}", "ファイルが大きすぎます({n} バイト > {m}): {p}"),
    "digest.json이 깨져 새로 시작합니다": ("digest.json was damaged, starting over", "digest.json が壊れているため最初から作り直します"),
    "정리 형식이 맞지 않음": ("unexpected summary format", "まとめの形式が一致しません"),
    "설정 오류: {e}": ("Config error: {e}", "設定エラー: {e}"),
    # 목표 등록
    "목표 파일이 깨져 읽을 수 없습니다: {p}. `/compass:goal <목표>`로 다시 등록하면 깨진 파일은 옆에 보관하고 새로 시작합니다":
        ("The goal file is damaged and can't be read: {p}. Set the goal again with `/compass:goal <goal>`; the damaged file is kept next to the new one",
         "目標ファイルが壊れていて読めません: {p}。`/compass:goal <目標>` で登録し直すと、壊れたファイルは横に残して新しく始めます"),
    "목표 파일을 열 수 없습니다: {p} ({e}). 파일과 폴더의 권한을 확인하세요":
        ("Can't open the goal file: {p} ({e}). Check the file and folder permissions", "目標ファイルを開けません: {p} ({e})。ファイルとフォルダーの権限を確認してください"),
    "상위 폴더의 목표 파일이 깨져 읽을 수 없습니다: {p}. 고치려면 `estc.py --project {q} intent \"<목표>\"`로 그 폴더에 다시 등록하세요. 깨진 파일은 옆에 보관합니다":
        ("The goal file in the parent folder is damaged and can't be read: {p}. To repair it, set the goal for that folder again with `estc.py --project {q} intent \"<goal>\"`; the damaged file is kept next to the new one",
         "上位フォルダーの目標ファイルが壊れていて読めません: {p}。直すには `estc.py --project {q} intent \"<目標>\"` でそのフォルダーに登録し直してください。壊れたファイルは横に残します"),
    "파일을 읽거나 쓰지 못했습니다: {p} ({e}). 파일과 폴더의 권한, 남은 공간을 확인하세요":
        ("Couldn't read or write the file: {p} ({e}). Check the file and folder permissions and the free disk space",
         "ファイルを読み書きできませんでした: {p} ({e})。ファイルとフォルダーの権限、空き容量を確認してください"),
    "깨진 목표 파일을 보관했습니다: {p}. 이전 판정 이력은 이어지지 않습니다.":
        ("Kept the damaged goal file: {p}. The earlier check history doesn't carry over.", "壊れた目標ファイルを残しました: {p}。以前の判定履歴は引き継がれません。"),
    "이전 목표": ("Previous goal", "前の目標"),
    "{g} (이어가기: `estc.py {p}intent --continue {s}`)": ("{g} (to continue it: `estc.py {p}intent --continue {s}`)", "{g} (続ける場合: `estc.py {p}intent --continue {s}`)"),
    "보여 준 뒤에 그 목표가 바뀌었습니다. `estc.py status`로 다시 확인하세요.":
        ("That goal has changed since it was shown. Check again with `estc.py status`.", "表示した後にその目標が変わりました。`estc.py status` でもう一度確認してください。"),
    "이 세션에는 이미 목표가 있습니다. 바꾸려면 `/compass:goal <새 목표>`를 쓰세요.":
        ("This session already has a goal. To change it, use `/compass:goal <new goal>`.",
         "このセッションにはすでに目標があります。変えるには `/compass:goal <新しい目標>` を使ってください。"),
    "이어갈 이전 목표가 없습니다.": ("There is no previous goal to continue.", "続けられる前の目標がありません。"),
    "새 목표와 --continue는 함께 쓸 수 없습니다.": ("A new goal can't be combined with --continue.", "新しい目標と --continue は同時に使えません。"),
    "세션 ID 형식이 맞지 않습니다: {s}": ("Invalid session ID: {s}", "セッション ID の形式が正しくありません: {s}"),
    "목표가 비어 있습니다.": ("The goal is empty.", "目標が空です。"),
    "🧭 True North 등록: {g}": ("🧭 True North set: {g}", "🧭 True North 登録: {g}"),
    "✨ ─────── 항로 고정 ─────── ✨": ("✨ ────── COURSE SET ────── ✨", "✨ ─────── 針路固定 ─────── ✨"),
    "상위 폴더({p})의 목표는 그대로 두고 이 폴더에만 등록했습니다. 상위 목표를 바꾸려면 `--project {q}`를 붙여 다시 등록하세요.":
        ("The goal in the parent folder ({p}) is unchanged; this one applies to this folder only. To change the parent goal, set it again with `--project {q}`.",
         "上位フォルダー({p})の目標はそのままで、このフォルダーにだけ登録しました。上位の目標を変えるには `--project {q}` を付けて登録し直してください。"),
    "⚠ Compass 비활성: 키가 없습니다. `estc.py setup` 안내를 따르세요.":
        ("⚠ Compass inactive: no key. Follow `estc.py setup`.", "⚠ Compass 無効: キーがありません。`estc.py setup` の案内に従ってください。"),
    # 상태
    "(미설정)": ("(not set)", "(未設定)"),
    "키": ("Key", "キー"), "판정": ("Judge", "判定"), "임계값": ("Thresholds", "しきい値"), "라벨": ("Labels", "ラベル"), "모델": ("Model", "モデル"),
    "맥락 소스": ("Context source", "文脈ソース"), "작업 정리": ("Work summary", "作業まとめ"),
    "있음 ({s})": ("present ({s})", "あり ({s})"), "없음": ("none", "なし"), "오류": ("error", "エラー"),
    "환경변수 JEV_API_KEY": ("environment variable JEV_API_KEY", "環境変数 JEV_API_KEY"),
    " → claude 명령이 없어 Compass 비활성": (" → no claude command, Compass inactive", " → claude コマンドがなく Compass 無効"),
    "Jev (키 없음 → Compass 비활성)": ("Jev (no key → Compass inactive)", "Jev (キーなし → Compass 無効)"),
    "방향 ≥ {d} · 부합도 ≥ {a} ({n})": ("direction ≥ {d} · fit ≥ {a} ({n})", "方向 ≥ {d} · 適合度 ≥ {a} ({n})"),
    "보정됨: 실제 Jev 28건, 홀드아웃 11/14": ("calibrated: 28 real Jev calls, holdout 11/14, Korean", "較正済み: 実際の Jev 28 件、ホールドアウト 11/14、韓国語"),
    "사용자 조정: 보정 근거 없음": ("adjusted by you: not calibrated", "ユーザー調整: 較正の根拠なし"),
    "{n}건 (맞음 {o} · 틀림 {w})": ("{n} (right {o} · wrong {w})", "{n} 件 (正しい {o} · 誤り {w})"),
    "설정 {m} · 마지막 응답 {l} · 보정 기준 {c}": ("set to {m} · last response {l} · calibrated on {c}", "設定 {m} · 最後の応答 {l} · 較正基準 {c}"),
    "(기록 없음)": ("(none yet)", "(記録なし)"),
    "{s} (모드: {o})": ("{s} (mode: {o})", "{s} (モード: {o})"),
    "없음 (플러그인 설정 work_summary를 켜면 작업이 끝날 때 만든다)":
        ("none (turn on the plugin setting work_summary to make one after each task)", "なし (プラグイン設定 work_summary をオンにすると作業の終わりに作成)"),
    "마지막 정리 실패({at}): {e}": ("last summary failed ({at}): {e}", "最後のまとめに失敗({at}): {e}"),
    "- 대상:": ("- Subject:", "- 対象:"), "- 연결:": ("- Link:", "- つながり:"), "- 된 일:": ("- Done:", "- 完了:"), "- 진행 중:": ("- In progress:", "- 進行中:"),
    # 설정 안내
    "Compass 설정 안내": ("Compass setup", "Compass の設定案内"),
    "- 프로젝트: {p}": ("- Project: {p}", "- プロジェクト: {p}"),
    "- 상태 폴더: {p} (내부 .gitignore로 커밋 제외)": ("- State folder: {p} (its own .gitignore keeps it out of commits)", "- 状態フォルダー: {p} (内部の .gitignore でコミット対象外)"),
    "- 키: 찾았습니다 ({s}). 값은 표시하지 않습니다.": ("- Key: found ({s}). The value isn't shown.", "- キー: 見つかりました ({s})。値は表示しません。"),
    "- 판정: 키가 없어 Claude {m}로 판정합니다. 바꾸려면 `estc.py config set claude_model sonnet --global`":
        ("- Judge: no key, so Claude {m} judges. To change it: `estc.py config set claude_model sonnet --global`",
         "- 判定: キーがないため Claude {m} が判定します。変えるには `estc.py config set claude_model sonnet --global`"),
    "- 아래 키 등록은 Jev로 판정하고 싶을 때만 필요합니다.": ("- You need the key below only if you want Jev to judge.", "- 以下のキー登録は Jev で判定したい場合だけ必要です。"),
    "- 키: 없습니다. 각자 {url} 에서 발급받아 아래 중 하나로 직접 등록하세요. 채팅에 붙여넣지 마세요.":
        ("- Key: none. Get your own at {url} and add it yourself in one of these ways. Don't paste it into the chat.",
         "- キー: ありません。各自 {url} で発行し、次のいずれかで自分で登録してください。チャットに貼り付けないでください。"),
    "    0) 공용 파일(권장): {p}  (키 한 줄만, chmod 600, 모든 프로젝트에서 사용)":
        ("    0) Shared file (recommended): {p}  (the key on one line, chmod 600, used by every project)", "    0) 共用ファイル(推奨): {p}  (キーを 1 行だけ、chmod 600、全プロジェクトで使用)"),
    "    1) 환경변수:  export JEV_API_KEY=...   (셸에서 직접 입력)": ("    1) Environment variable:  export JEV_API_KEY=...   (type it in your shell)", "    1) 環境変数:  export JEV_API_KEY=...   (シェルで直接入力)"),
    "    2) 파일:      {p}  (키 한 줄만, chmod 600)": ("    2) File:      {p}  (the key on one line, chmod 600)", "    2) ファイル:  {p}  (キーを 1 行だけ、chmod 600)"),
    "    3) 파일 위치 지정:  export COMPASS_KEY_FILE=/경로/키파일": ("    3) File location:  export COMPASS_KEY_FILE=/path/to/keyfile", "    3) ファイルの場所を指定:  export COMPASS_KEY_FILE=/path/to/keyfile"),
    "- 프로젝트가 git 저장소라면 .gitignore에 `.env*` 와 `.compass/` 를 추가하세요.":
        ("- If the project is a git repository, add `.env*` and `.compass/` to .gitignore.", "- プロジェクトが git リポジトリなら .gitignore に `.env*` と `.compass/` を追加してください。"),
    "- 다음: `estc.py doctor` 로 키 유효성 확인, `estc.py intent \"<목표>\"` 로 목표 등록":
        ("- Next: check the key with `estc.py doctor`, set a goal with `estc.py intent \"<goal>\"`", "- 次: `estc.py doctor` でキーを確認し、`estc.py intent \"<目標>\"` で目標を登録"),
    # 점검
    "판정: Claude {m} (judge={j}, Jev 키 {k})": ("Judge: Claude {m} (judge={j}, Jev key {k})", "判定: Claude {m} (judge={j}、Jev キー {k})"),
    "있음": ("present", "あり"),
    "claude 명령: {p}": ("claude command: {p}", "claude コマンド: {p}"),
    "찾을 수 없음": ("not found", "見つかりません"),
    "✅ Compass 사용 가능 (모델 이름과 로그인은 첫 판정 때 확인됩니다)":
        ("✅ Compass is ready (the model name and sign-in are checked on the first verdict)", "✅ Compass を使えます (モデル名とログインは最初の判定で確認されます)"),
    "✅ Compass 사용 가능": ("✅ Compass is ready", "✅ Compass を使えます"),
    "키 존재: 예 ({s})": ("Key present: yes ({s})", "キーの有無: あり ({s})"),
    "키 존재: 아니오 (각자 {url} 에서 발급 후 `estc.py setup` 안내대로 등록)":
        ("Key present: no (get your own at {url}, then follow `estc.py setup`)", "キーの有無: なし (各自 {url} で発行し、`estc.py setup` の案内どおりに登録)"),
    "키 파일 권한: {m} (소유자만)": ("Key file permissions: {m} (owner only)", "キーファイルの権限: {m} (所有者のみ)"),
    "키 파일 권한: {m} → chmod 600 권장": ("Key file permissions: {m} → chmod 600 recommended", "キーファイルの権限: {m} → chmod 600 を推奨"),
    "❌ curl 없음": ("❌ curl not found", "❌ curl がありません"),
    "✅ 키 유효: GET /v1/models HTTP 200, 모델 {n}": ("✅ Key is valid: GET /v1/models HTTP 200, models {n}", "✅ キーは有効: GET /v1/models HTTP 200、モデル {n}"),
    "ℹ️ 설정 모델 {m}은 버전 고정 ID입니다(모델 목록은 별칭만 보여 줍니다)":
        ("ℹ️ The configured model {m} is a pinned version ID (the model list shows aliases only)", "ℹ️ 設定モデル {m} はバージョン固定 ID です(モデル一覧は別名だけを表示)"),
    "⚠️ 설정 모델 {m}이 목록에 없습니다": ("⚠️ The configured model {m} isn't in the list", "⚠️ 設定モデル {m} が一覧にありません"),
    "❌ 키 검증 실패: {e}": ("❌ Key check failed: {e}", "❌ キーの確認に失敗: {e}"),
    "설정 {m} · 보정 기준 {c}": ("set to {m} · calibrated on {c}", "設定 {m} · 較正基準 {c}"),
    " (별칭은 새 버전으로 움직일 수 있음, 고정: `config set model {c}`)":
        (" (the alias can move to a new version; pin it with `config set model {c}`)", " (別名は新しいバージョンに移ることがあります。固定: `config set model {c}`)"),
}

# "표현만 모호" 판정을 훅이 알아보는 문구
CLEAR_MARKS = ("방향은 맞고 표현만 모호합니다", "The direction is right; only the wording is unclear", "方向は合っていて、表現だけがあいまいです")

VAGUE = tuple(f"({word})" for word in ("요청 모호", *TEXT["요청 모호"]))  # 판정 줄에서 모호 판정을 알아보는 표시
CLEAR_LINES = tuple(f"{word}: {mark}" for word, mark in zip(("보완", *TEXT["보완"]), CLEAR_MARKS))
IMAGE_LINES = tuple(f"{word}:" for source in ("이미지", "카드") for word in (source, *TEXT[source]))


def t(source, **values):
    text = source if LANG == "ko" else TEXT.get(source, (source, source))[LANGS.index(LANG) - 1]
    return text.format(**values) if values else text


def detect(sample):
    """글자로 언어를 고른다. 한글이 있으면 한국어, 가나가 있으면 일본어, 로마자만 있으면 영어. 한자만 있으면 알 수 없다."""
    sample = sample or ""
    if re.search(r"[가-힣]", sample):
        return "ko"
    if re.search(r"[ぁ-ゖァ-ヺ]", sample):
        return "ja"
    return "en" if re.search(r"[A-Za-z]", sample) and not re.search(r"[一-鿿]", sample) else None


def _configured(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("lang")
    except (OSError, ValueError, AttributeError):
        return None  # 깨진 설정은 estc.py가 설정을 읽을 때 오류로 알린다


def use(project, sample="", shared=None):
    """이번 실행의 언어를 정한다."""
    global LANG
    shared = shared or shared_file("config.json")
    chosen = env("COMPASS_LANG") or _configured(state_dir(project) / "config.json") or _configured(shared)
    if chosen not in LANGS:
        system = next((os.environ[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if os.getenv(k)), "")[:2].lower()
        chosen = detect(sample) or (system if system in LANGS else "en")
    LANG = chosen
    return LANG
