# kindle-cap

[![CI](https://github.com/padawansato/kindle-cap/actions/workflows/ci.yml/badge.svg)](https://github.com/padawansato/kindle-cap/actions/workflows/ci.yml)

macOS の Amazon Kindle アプリで表示中の書籍を、ページ送りと撮影を自動化して 1 冊分の PDF にまとめる CLI ツール。

> [!CAUTION]
> **個人利用前提のツールです**。購入済みの書籍を別の閲覧環境（タブレットや OCR の入力）に流すために、画面を「目で読む代わりに自動でスクリーンショットする」だけのものです。**Kindle の DRM を回避する目的のものではなく、暗号化解除や複製の自動配布等は意図していません**。利用は購入者ご自身の責任で、書籍の利用規約に従ってください。

## 主な機能

- macOS の `screencapture` と `osascript` だけで動く（外部の DRM 解除ツール等は不要）
- 矢印キーを送って自動でページめくり
- ページ送り方向を `--direction rtl|ltr` で指定（rtl = 右綴じ / ltr = 左綴じ）
- 書籍末尾を自動検出して停止（ページ数の事前指定は不要。`--max-pages` は保険の上限）
- 撮影中に Kindle を前面に出さない（既定の `--background`）。Kindle の窓を他の窓の裏に置いたまま、Mac で別の作業をしながら回せる
- ページ送りの後は決め打ちで待たず、画面が変わって落ち着いたらすぐ撮る（既定の `--background`）。PNG の保存は別スレッドで行う
- `img2pdf` で PNG をストリーム出力で結合（1000 ページでもメモリ使用量は一定）
- 撮影中は `[i/上限] capturing page` のリアルタイム進捗表示（分母は `--max-pages` で、実際のページ数ではない）
- 本を開いた直後に出る読書位置の同期シート（「最新の位置に移動」等）は自動で閉じる

## 必要環境（最低条件）

- macOS 14+
- Python 3.12+
- [uv](https://github.com/astral-sh/uv)
- Amazon Kindle.app（[Mac App Store 等から](https://www.amazon.co.jp/kindle-dbs/fd/kcp-mac)）
- 使用しているターミナルアプリにアクセシビリティ権限
  - `システム設定 > プライバシーとセキュリティ > アクセシビリティ` で当該アプリを許可
  - **権限は `osascript` を呼び出した親プロセスに付与される仕組み**のため、VS Code 統合ターミナル / iTerm2 / Terminal.app など、お使いのアプリ自体に許可が必要

## 動作確認済み環境（実機検証済み）

| 項目 | 値 |
|---|---|
| マシン | MacBook Air (Apple M1, 8 GB RAM) |
| OS | macOS 26.0.1 (Tahoe) |
| Kindle.app | 7.71（背面撮影・kindle-cap-all の実測、v0.16.8 以降）。7.68 は v0.16.6 まで、7.50 は v0.7.0 以前の前面撮影で確認 |
| ディスプレイ | 内蔵 Retina LCD（物理 2560x1600 / 論理 1440x900）単体使用 |

## 未検証の組み合わせ（理論上動くはずだが報告なし）

- Intel Mac、M2/M3 系 Apple Silicon
- macOS 14 / 15
- Kindle.app の他バージョン
- 外部ディスプレイ／マルチディスプレイ環境

### 環境依存の補足

実装上、コード自体は **マウス位置やディスプレイサイズに直接依存しません**。既定の `--background` は Kindle の窓 ID を指定してその窓だけを撮影し、`--foreground` では Kindle ウィンドウの絶対座標を毎ページ取り直して `screencapture -R x,y,w,h` でその範囲を撮影します。ただし以下は環境による:

- **撮影 PNG の解像度**: Retina なら 2x、non-Retina なら 1x（PDF の画質に影響）
- **キャプチャ速度**: マシン性能（M1 ≦ M3 Pro 等）
- **書籍方向**: Kindle for Mac 上の `direction` は紙の綴じ方向と一致しないケースあり（後述）

## インストール

```bash
git clone https://github.com/padawansato/kindle-cap.git
cd kindle-cap
uv sync
```

## 使い方

### 基本

```bash
# 1. Kindle.app で書籍を開き、表紙ページを表示する（Cmd+G で先頭ジャンプも可）
# 2. 撮影実行（direction を自動判定する場合）。開始時に一度だけ Kindle が前面に出るが、
#    以後は他のアプリに切り替えて作業してよい（Kindle の窓は隠さず・最小化せず・同じデスクトップに置いておく）
uv run kindle-cap \
  --name my-book \
  --auto-direction \
  --wait 1.5

# 明示指定（rtl/ltr が分かっている場合）
uv run kindle-cap \
  --name my-book \
  --direction rtl \
  --wait 1.5
```

実行後の出力:

```text
output/my-book/
  page_001.png
  page_002.png
  ...
output/my-book.pdf
```

### オプション

| オプション | 必須 | デフォルト | 説明 |
|---|---|---|---|
| `--max-pages N` | | `3000` | 1 冊あたりの撮影上限（保険）。末尾は自動検出するので通常は指定不要。上限で切れたときは警告を出す |
| `--direction rtl\|ltr` | ※ | — | `rtl`=右綴じ（右矢印で次ページ）、`ltr`=左綴じ（左矢印で次ページ） |
| `--auto-direction` | ※ | off | 表紙起点で direction を試写判定。**起点フレーム（表紙）は `page_001.png` として保存し**、試写は `page_002.png` 以降に流用（重複撮影なし） |
| `--name NAME` | | （対話プロンプト） | 出力ディレクトリ名 |
| `--wait SEC` | | `1.0` | ページ送りの後、画面が変わるのを待つ上限秒。既定の `--background` は画面が変わって落ち着いたらすぐ撮るので、ふつうは上限まで待たない（上限まで変わらなければ、末尾かキーの取りこぼしとみなして送り直す）。`--foreground` では毎ページこの秒数待つ |
| `--out PATH` | | `./output` | 出力先 |
| `--keep-png / --no-keep-png` | | `--keep-png` | 中間 PNG を保持するか |
| `--dry-run` | | off | 1 枚だけ撮って位置確認用に保存（PDF は作らない） |
| `--pdf-jpeg-quality N` | | （未指定） | PDF 埋め込み画像を JPEG quality N (1-100) で再圧縮。未指定時は lossless PNG 埋め込み。**テキスト書籍は 80 程度推奨で PDF サイズが ~1/10 に** (issue #50) |
| `--pdf-gray-levels N` | | （未指定） | 色のないページ（文字だけのページ）を N 階調（2 / 4 / 16 / 256）のグレー PNG で PDF に埋め込む。**16 なら JPEG quality 80 の約半分のサイズで、文字の輪郭にノイズも出ない**。色のあるページは `--pdf-jpeg-quality` の指定に従う。本文に少しでも色（青いリンク文字など）があるページはグレーにしないので、縮む量は本による（文字だけの本で約 40% 減、色付きの文字が多い本はほぼ変わらない）。PNG は変えない (issue #146) |
| `--progress / --no-progress` | | `--no-progress` | `--pdf-jpeg-quality` / `--pdf-gray-levels` 指定時のページ変換ループ進捗を `tqdm` で stderr に表示。1000+ ページ書籍で「ハングしたのか」を判別できるようにする (issue #53) |
| `--background / --foreground` | | `--background` | `--background` は Kindle を前面に出さず、窓 ID 指定のキャプチャと Kindle 宛てのキー送信で撮る。他の窓で覆っていてもよいが、隠す（Cmd+H）・最小化・別のデスクトップへ移すと撮れないので、戻るまで待つ（警告を出す）。`--foreground` は従来の前面撮影（画面領域キャプチャ） (issue #84) |
| `--verbose` / `-v`、`--quiet` / `-q`、`--log-file PATH` | | off | DEBUG ログ（osascript の入出力が見える）/ WARNING 以上のみ / ログをファイルにも記録（長時間ジョブの保険） |
| `--crop-top N` | | `0` | 撮影矩形の上端から N 論理ポイント削る。固定型書籍でウィンドウ左上の信号機ボタンが写り込む場合に指定。まず `--dry-run` で `output/dry_run.png` を見て値を決める（Retina でもポイント単位のまま） (issue #69) |

※ `--direction` または `--auto-direction` のいずれかが必須（同時指定はエラー）

> [!IMPORTANT]
> **direction についての注意**: Kindle for Mac 上の `direction` は紙の綴じ方向と必ずしも一致しない。リフロー型の和書（縦書き）でも左矢印で次ページ（`ltr`）になるケースがある。
> **推奨**: `--auto-direction` で表紙起点の試写による自動判定を使う（`--dry-run` で当てっこする手間が消える）。明示指定したい場合は従来通り `--direction rtl|ltr` も使える。

### kindle-cap-all — ライブラリの全書籍を一括キャプチャ

本を 1 冊ずつ手で開いて 1 ページ目を出す準備は不要。Kindle.app のライブラリ画面を
アクセシビリティ API で読み取り、書籍を順に「開く → 先頭まで戻す → 全ページ撮影 → PDF → 閉じる」する。

```bash
# まず何が対象になるか確認（撮影しない）
uv run kindle-cap-all --list

# 全部撮る（既に output/<書籍名>.pdf がある本は飛ばすので、中断しても再実行で続きから）
uv run kindle-cap-all --pdf-jpeg-quality 80 --pdf-gray-levels 16 --log-file output/kindle-cap-all.log

# 絞り込み: タイトル部分一致 / 冊数上限 / Send to Kindle した PDF も含める
uv run kindle-cap-all --only 入門 --limit 3
uv run kindle-cap-all --include-pdf

# 撮影後に読書位置を戻さない（既定は戻す）
uv run kindle-cap-all --no-restore-position
```

- 未ダウンロードの本はその場でダウンロードしてから開く（1 冊あたり数秒〜数十秒）
- 綴じ方向と先頭は自動判定: キーを押して画面が変わったとき、リーダーのステータスの番号（Kindle 7.71 は現在ページの数字だけ、7.68 までは `N ページ中の M ページ目`）が増えたか減ったかで前/次を見分け、前ページキーを画面が変わらなくなるまで送る。番号の無い本は見分けられないので、左端を先頭とみなして警告を残す
- 末尾は `kindle-cap` と同じく「同じ画面が続いた」で検出するが、1 回では決めない。待って撮り直し、それでも同じなら次ページキーを送り直して、なお同じときだけ末尾とする。`--max-pages`（既定 3000）は保険
- Kindle 7.71 はリーダーのツールバーが出ている間ページ送りが効かない。ツールバーはマウスが Kindle の窓の上端を通ると出て、自然には消えない。毎ページ確かめて隠すので、撮影中にマウスを動かしてもページは飛ばず、ツールバーも写らない
- 撮影ループ中は Kindle を前面に出さない（既定の `--background`）。本を開く・先頭に戻す・閉じる工程だけ一瞬前面に出てキー入力を受けるので、その数秒だけ入力を控える。Kindle の窓は隠さず・最小化せず・同じデスクトップに置いておく（`&&` で `book-ocr` を続けて放置運用するのにも向く）
- 本を開いた直後に出る読書位置の同期シート（「最新の位置に移動」等）は自動で閉じる
- 読書位置の復元（既定の `--restore-position`）: 本を開いた直後にステータス文から読書位置を記録し、撮影の後に「その他のオプション」→「次の位置No.に移動:」で元の位置へ戻してから閉じる。表紙などで位置が読めない本や先頭だった本は戻さない（撮影後は末尾に移ったまま）。復元に失敗しても撮影結果は残し、警告ログだけ出す。`--no-restore-position` なら従来どおり末尾に移ったまま（Kindle 側の「読了」扱い）。Kindle 7.68 の位置番号（`位置No.`）の本と、7.71 のページ番号の本（メニューは「次のページに移動:」）で実測。7.71 では指定ページを含む画面に着くので 1 画面手前になることがあり、移動前の位置が「戻り先の印」としてスライダーに残る。開いた時点で印が残っている本は、どの番号が現在位置か特定できないので戻さない
- 飛ばすもの: サンプル本（書籍情報シートが割り込むなど挙動が違う）、`巻`（漫画などのシリーズ。**方針として対象外**で、対応予定なし）、既定では Send to Kindle した PDF
- 要件: システム設定 > プライバシーとセキュリティ > アクセシビリティ でターミナルを許可。Amazon Kindle.app 7.71 で実測（UI 構造が変わると追従が必要）

### 既存 PNG から PDF だけ再生成

```bash
uv run kindle-cap-pdf output/my-book
# → output/my-book.pdf を再生成

# JPEG 再圧縮で PDF サイズを縮小 (テキスト書籍向け)
uv run kindle-cap-pdf output/my-book --pdf-jpeg-quality 80

# 1000+ ページ書籍は --progress で JPEG 変換中の進捗を確認
uv run kindle-cap-pdf output/my-book --pdf-jpeg-quality 80 --progress

# 撮影済みの本をさらに小さく作り直す（文字だけのページを 16 階調のグレーで埋め込む）
uv run kindle-cap-pdf output/my-book --pdf-jpeg-quality 80 --pdf-gray-levels 16
```

### book-ocr — OCR で Markdown / index.json を生成（オプション）

> [!TIP]
> **AI で読ませる用途は markdown を推奨**。本ツールの出力 PDF は典型的に 100 MB 〜 1 GB と大きく、Claude Code の `Read` ツールには **100 MB 上限 + `poppler` (`pdftoppm`) 依存** があるため直接渡せない。`book-ocr` で生成した markdown はサイズが PDF の約 1/500、token も 1/3-1/5 と効率的で、`Read` でそのまま開ける。PDF は視覚確認・人間閲覧用と割り切るのが実用的（実測レポート: [`docs/ai-readability/2026-05-20.md`](docs/ai-readability/2026-05-20.md)）。

撮影後に `book-ocr` を実行すると [YomiToku](https://github.com/kotaro-kinoshita/yomitoku) で OCR し、grep 可能な Markdown と index.json を生成する（既存 PNG / PDF はそのまま残る）。

```bash
# YomiToku を含めて再インストール（約 1.5GB の追加依存）
uv sync --extra ocr

# キャプチャ → OCR を && で連結して一気に実行（推奨）
uv run kindle-cap --name my-book --auto-direction \
  && uv run book-ocr output/my-book/
```

> [!TIP]
> `book-ocr` は 200 ページ本で約 1 時間かかる（後述の性能の目安を参照）。撮影と OCR を別々に打つと OCR の打ち忘れや待ち時間の分断が起きやすいので、上記のように **`&&` で連結して 1 回の実行にまとめ、放置しておく**のがおすすめ。連結は `;` ではなく `&&` にすること — `;` だとキャプチャが途中で失敗しても OCR が走ってしまい、不完全な PNG 群を延々処理してしまう。

実行後の出力:

```text
output/my-book/
  page_001.png ...                # 既存（キャプチャ時）
  index.json                      # 新規。{title, page_count, captured_at, ocr_engine, ocr_engine_version, ocr_settings, ocr_runtime, pages}
  my-book.md                      # 新規。全文連結（<!-- page:NNN --> 区切り）— grep 一発用
  pages/
    page_001.md ...               # 新規。ページ単位 Markdown
    page_001.json ...             # 新規。OCR の生 JSON（文字座標つき）
  my-book.searchable.pdf          # --searchable-pdf 指定時。文字をコピー・検索できる PDF
output/my-book.pdf                # 既存。視覚確認用
```

#### コピー・検索できる PDF を作る（`--searchable-pdf`）

`output/my-book.pdf` は画像だけの PDF なので文字を選択できない。`--searchable-pdf` を付けると、OCR の生 JSON（`pages/page_NNN.json`）の文字座標を使って `output/my-book.pdf` に不可視のテキスト層を重ね、`output/my-book/my-book.searchable.pdf` を作る（issue #70）。画像は再エンコードしないので、サイズは元 PDF + 数 MB、所要時間は 1000 ページで約 1 分（実測 68 秒、メモリ 100MB）。

```bash
# OCR と同時に作る
uv run book-ocr output/my-book/ --searchable-pdf

# OCR 済み（JSON あり）なら再 OCR なしで PDF だけ作る
uv run book-ocr output/my-book/ --skip-existing --searchable-pdf
```

- yomitoku 標準の searchable PDF は使わず自前で描く。標準実装は語の 15〜20% を落とし、縦書きを全角化（「6時半」→「６時半」）して 1 文字ずつ描くため、検索・コピーで実用にならなかった
- 縦書きも語単位で 1 オブジェクトとして描くので、ドラッグ選択・コピーで分断されない
- v0.5.0 より前に OCR したページは JSON が無いためテキスト層が付かない。該当ページ番号を警告に列挙するので、必要なら `--skip-existing` を外して再 OCR する
- `output/my-book.pdf` が無い場合は PNG から画像 PDF を組む。別の PDF を元にしたいときは `--source-pdf PATH`

#### book-ocr のオプション

| オプション | デフォルト | 説明 |
|---|---|---|
| `--name TEXT` | book_dir の basename | 書籍名（Markdown ファイル名と index.json に反映） |
| `--device mps\|cpu\|cuda` | `mps` | OCR 推論デバイス（Apple Silicon は `mps` 推奨） |
| `--reading-order auto\|left2right\|top2bottom\|right2left` | `auto` | 読み順（自動検出推奨） |
| `--page-order auto\|rtl\|ltr\|off` | `auto` | 見開きキャプチャのページ順。`auto` は縦書きが多ければ右ページ先。片方のページを全部読んでからもう片方へ進み、縦書き 2 段組で上段末尾と下段先頭に割れた段落は連結し、縦書き本文より上にあるページ見出しは先頭に移す。`off` で yomitoku の順のまま。既存の md に適用するには `--skip-existing` を外して再実行（再 OCR）が必要 (issue #95) |
| `--ignore-meta / --no-ignore-meta` | `--ignore-meta` | Kindle のヘッダー/フッターを除外 |
| `--out PATH` | `<book_dir>` | 出力先（省略時は book_dir に書き戻す） |
| `--chunk-size N` | None | ページを N 枚ずつ分割して OCR (issue #36)。巨大本で timeout 回避＆スケール改善 |
| `--timeout-sec N` | `1800.0` | yomitoku subprocess 1 回の timeout (秒、issue #37)。chunked 実行時は 1 chunk あたり |
| `--start-page N` | `1` | OCR 開始ページ番号 (1-indexed inclusive、issue #39) |
| `--end-page M` | None | OCR 終了ページ番号 (1-indexed inclusive、省略時は最後まで、issue #39) |
| `--progress / --no-progress` | `--progress` | chunked 実行時に tqdm で chunk 進捗を stderr に表示 (issue #38) |
| `--skip-existing` | off | 既存 `pages/page_NNN.md` があるページは OCR をスキップ (issue #41)。失敗後の再走を高速化 |
| `--ignore-disk-check` | off | 起動時のディスク容量 preflight をバイパス (issue #48)。デフォルトは入力 PNG × 1.5 マージンで out_dir / tempdir 残量を確認し、不足なら exit 1 |
| `--figure / --no-figure` | `--figure` | ページ内の図表を画像として `figures/` に切り出し、`pages/page_NNN.md` に `<img>` 参照として埋め込む |
| `--searchable-pdf` | off | OCR JSON から文字をコピー・検索できる `<title>.searchable.pdf` を作る (issue #70)。`--skip-existing` と併用で再 OCR なしに PDF だけ作り直せる |
| `--source-pdf PATH` | `<book_dir の親>/<book_dir 名>.pdf` | `--searchable-pdf` の元になる画像 PDF。無ければ PNG から組む |

#### 性能の目安（Apple Silicon MPS）

- 1 ページあたり約 7〜9 秒（小規模、`--chunk-size` 不使用）
- バッチサイズが大きくなると per-page 時間が悪化（10p: 13s/p → 50p: 19s/p）。**100 ページ超は `--chunk-size 50` 推奨**
- 200 ページ本（chunked）: 約 65 分 / 500 ページ本（chunked）: 約 160 分
- 縦書き・横書きどちらも対応
- yomitoku の `subprocess.run(timeout=1800s)` で各 chunk が中断されるため、`--chunk-size 50` だと 1 chunk あたり ~16 分で安全マージン内

詳細な PoC レポートは [`docs/ocr-bench/2026-04-28.md`](docs/ocr-bench/2026-04-28.md)、読み順の実験は [`docs/ocr-bench/2026-10-11-reading-order.md`](docs/ocr-bench/2026-10-11-reading-order.md) を参照。

### book-epub — 読み上げ可能な図表入り EPUB を生成（オプション）

`book-ocr` の成果物（`pages/*.md` + `figures/`）から、リフロー型 EPUB 3 を生成する。
Send to Kindle で取り込めば、Kindle アプリの読み上げ機能（Assistive Reader）で聴ける。

```bash
# OCR (図表切り出しはデフォルト有効) → EPUB 組立
uv run book-ocr output/my-book/ && uv run book-epub output/my-book/

# EPUB だけ作り直し（再 OCR 不要）
uv run book-epub output/my-book/ --title "正式な書名" --author "著者名"
```

| オプション | デフォルト | 説明 |
|---|---|---|
| `--title TEXT` | index.json の title → ディレクトリ名 | 書名 |
| `--author TEXT` | なし | 著者名 (EPUB メタデータ) |
| `--out PATH` | `<book_dir>/<title>.epub` | 出力先 |
| `--skip-pages SPEC` | なし | EPUB に入れないページ番号（例: `4-9,48`）。原本の目次ページなど OCR ノイズが多く読み上げの邪魔になるページを外す (issue #68) |
| `--join-pages` / `--no-join-pages` | on | ページ末尾で切れた文を次ページ先頭の段落と連結する。前ページが終端記号（`。」）` など）で終わらず、次ページが見出し・字下げ・箇条書き・開き括弧で始まらないときだけ連結する。ページ端のノンブル・柱は飛ばして判定する。`pages/*.md` は変更しない |

- 図表は本文の流れの中に埋め込まれ、`--figure_letter` で抽出した図中テキストは
  読み上げ対象の本文として図の近くに配置される
- `figures/` が無い書籍（v0.3.x 以前に OCR したもの）は警告つきでテキストのみの
  EPUB になる。図表入りにするには `book-ocr` を再実行する
- 空行で囲まれた 1 文字だけの段落（縦書きの装飾見出しが 1 文字ずつに割れたものや、図中ラベルの OCR ゴミ）は XHTML 変換時に落とす。`pages/*.md` は変更しない
- 読み上げの邪魔になる段落は EPUB に入れない: 2〜4 桁の数字だけの段落（ノンブル・原本目次のページ番号）と、書名と完全一致する段落（ページ上端の柱）。`pages/*.md` は変更しない
- 縦書き表示は未対応（読み上げ用途では横書きで実用上問題なし）

### よくある使い方

```bash
# 末尾まで撮る（ページ数の指定は不要。重い書籍は --wait を増やす）
uv run kindle-cap --name my-book --direction ltr --wait 2.0

# 冒頭 30 ページだけ
uv run kindle-cap --name short-book --direction rtl --max-pages 30

# 位置確認だけ（撮影しない）
uv run kindle-cap --direction rtl --dry-run

# 固定型書籍で信号機ボタンが写り込む場合、上端を削る（値は --dry-run で確認）
uv run kindle-cap --name fixed-book --auto-direction --crop-top 28

# 撮影から AI 用 markdown 生成まで一気通貫（&& 連結で放置運用）
uv run kindle-cap --name my-book --auto-direction --pdf-jpeg-quality 80 \
  && uv run book-ocr output/my-book/
```

## 仕組み

```text
CLI (typer)
  ↓ CaptureConfig
Orchestrator
  ↓ preflight → 開始時に 1 回 activate → for i in 1..max-pages: capture → arrow → wait（同一ページが 2 回続いたら終端として停止）
window.py / capture.py / keys.py / background.py / preflight.py
  ↓ subprocess / Quartz
osascript / screencapture / CGWindowListCreateImage / CGEventPostToPid
```

- 既定の `--background`: 開始時に 1 回だけ `osascript` で Kindle を前面化し、以後は窓 ID 指定の `CGWindowListCreateImage` で撮影、pid 宛ての `CGEventPostToPid` でページ送りキーを送る（前面化・マウス退避は毎ページやらない）
  - キーを送った後は、窓の画素のダイジェスト（sha256）を数十ミリ秒おきに見て、前のページから変わり 0.15 秒変化が無いところで撮る。`--wait` はその上限
  - 粗い画像が先に出て後から鮮明になる本に備え、各冊の最初の 5 枚と以後 5 枚に 1 枚は、撮った後も `--wait` 秒たつまで画面を見続ける。遅れて変わったら最後の画面を保存し、その本では落ち着きを待つ時間を延ばす（警告ログを出す）
- `--foreground`: 毎ページ `osascript` で前面化＋ウィンドウ位置を取得し、`screencapture -R x,y,w,h -x` で範囲をキャプチャ、`System Events` でキーを送る
- 撮影直後に Pillow で RGB に flatten（`img2pdf` 警告と PDF 肥大化を回避）
- ページ送り後は `--wait` 秒だけ待機
- 全ページ撮り終わったら `img2pdf` でストリーム出力 PDF 結合

詳細は [`docs/superpowers/specs/2026-04-25-kindle-screenshot-design.md`](docs/superpowers/specs/2026-04-25-kindle-screenshot-design.md) を参照。

## 既知の制約

- **タイトルバー映り込み**: 窓の内容を撮るため、タイトルバー（信号機ボタン）が上端に含まれる（既定の `--background` では窓の外にあるメニューバーは写らない）。`--crop-top N` で削れる（値は `--dry-run` で確認。実測では 28）
- **窓を隠さない**: 既定の `--background` では Kindle の窓を隠す（Cmd+H）・最小化する・別のデスクトップへ移すと撮れず、戻るまで警告を出して待つ。他の窓で覆うのは可
- **モード崩れに注意（`--foreground` のみ）**: 撮影中にユーザーが他アプリを最前面にすると矢印キーが他アプリに飛ぶ可能性（毎回 `activate` で緩和してるが完全ではない）
- **マルチディスプレイ対応**: 仮想スクリーン全体の座標系で動作する設計（純粋関数レベルでテスト済）。実機検証は単一ディスプレイで実施
- **描画が遅い書籍**: 既定の `--background` は画面が落ち着くのを自動で待つ。ページの切り替わりに `--wait`（既定 1 秒）より長くかかる本は `--wait` を上げる。`--foreground` は毎ページ `--wait` 秒待つだけなので、重い書籍では上げると安全
- **アクセシビリティ権限**: ターミナルに権限が必要。初回は OS の許可ダイアログを操作

## 開発

```bash
# 初回セットアップ
uv sync
uv run pre-commit install   # commit 前に ruff / mypy / 各種チェックを自動実行

# ユニットテスト
uv run pytest

# Kindle 起動済みでの実機テスト（live マーカー）
uv run pytest -m live

# 手動で全チェック
uv run ruff check src/ tests/
uv run ruff format --check src/ tests/
uv run mypy src/
uv run pre-commit run --all-files   # 上記をまとめて実行
```

## ライセンス

[MIT](LICENSE) © 2026 padawansato
