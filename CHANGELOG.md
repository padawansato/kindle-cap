# Changelog

このプロジェクトの変更履歴。形式は [Keep a Changelog](https://keepachangelog.com/) に準拠し、バージョニングは [Semantic Versioning](https://semver.org/) に従う。

## [Unreleased]

### Fixed

- 背面撮影（`--background`、既定）が、画面を 1 回読むたびに約 22MB のメモリを残していたのを直した（#172）。v0.18.0 で入れた「画面が変わって落ち着いたら撮る」処理は、窓の画素のダイジェストを 20ms おきに取る。このとき画素（`NSData`）を `bytes()` で複製していたが、PyObjC（12.2.2 で確認）は `bytes(NSData)` のたびにその `NSData` への参照を 1 つ残すので、画素が解放されなかった。複製せずにバッファとして直接読むようにした（ダイジェストの値は変わらない）
  - 実測: v0.18.5 の一括撮影は、撮影プロセスが 2 分で 25GB（うち 22GB は圧縮メモリ）に達し、毎秒約 0.25GB 増え続けた。画面なしの再現（21.7MB の `NSData` を 20 回）では、1 回あたり +21.8MB → +0.0MB
  - v0.18.0〜v0.18.5 のすべてに当てはまる。1 冊 2 分ほどの撮影では気づきにくいが、長い本や一括撮影ではメモリとスワップを使い切る
- `kindle-cap-all` の先頭戻しが、読み終えた本（開くと末尾にいる本）で終わらなくなっていたのを直した（#174）。本の末尾で次のページへ送ると評価ビューが出る。これを閉じる「閉じる」ボタンは、出た直後の 1 回目の押下が効かない（実測: 2 回目で閉じる）。閉じたものとして進んでいたので、先頭戻しが「最後のページ」と「評価ビュー」を行き来し、端に着いたと判定できなかった（5 分で 184 回、上限の 3,000 回まで約 80 分）。押した後にボタンが消えたかを確かめ、残っていれば押し直す（3 回まで）ようにした
  - v0.18.0 で先頭戻しの決め打ちの待ちをなくしたときに入った。v0.17.1 までは、待った後に押していたので起きなかった

## [0.18.5] - 2026-12-10

### Fixed

- 背面撮影（`--background`、既定）を長く続けると、撮影プロセスのメモリが増え続けていたのを直した（#168）。Kindle の窓を探すたびに、macOS の全窓の一覧（実測 約 1,700 件）が解放されずに残っていた。一覧を `for` の途中で読みやめると、PyObjC の列挙子が autorelease されたまま配列を掴み続け、CLI にはそれを片付ける run loop が無いため。窓の探索を `objc.autorelease_pool()` で囲んだ
  - 実測（24GB の Mac、`kindle-cap-all` を 4 時間 23 分）: 撮影プロセスが 5.6GB（ほぼ全量が圧縮メモリとスワップ）まで増えていた。1 ページあたり約 0.5MB、1 時間あたり約 1.2GB。本物の Kindle の窓で探索を 200 回繰り返したときの増分は、149MB → 0MB

## [0.18.4] - 2026-12-10

### Changed

- `book-ocr` は、OCR の子プロセス（yomitoku）に `PYTORCH_MPS_LOW_WATERMARK_RATIO=0.4` を渡すようにした（#165）。PyTorch の MPS は、既定だと GPU メモリを推奨上限の 1.4 倍まで回収しない。24GB の Mac ではこれが本体メモリを超えるので回収が働かず、子プロセスが 23GB まで膨らんで内蔵ディスクに 20GB のスワップを作り、並行の撮影が空き不足で止まった。環境変数を自分で設定していれば、その値を使う
  - 実測（24GB の Mac、`--chunk-size 50`、撮影と並行）: 子プロセスのメモリは最大 23GB → 13GB、スワップは 20.8GB → 10〜12GB、内蔵ディスクの空きは 9〜24GB の上下 → 21〜24GB で安定。1 ページあたりの時間は 17〜25 秒 → 7〜10 秒（別の本での比較）

## [0.18.3] - 2026-12-10

### Fixed

- `kindle-cap-all` が、ダウンロードが始まらない本で毎回 600 秒待っていたのを直した（#162）。Kindle がダウンロードを断った本（実測: Kindle のログに `ErrorAccessDenied`）は、画面にエラーが出ず、書籍ボタンの値も「本はダウンロードされていません」のまま変わらない。正常な本は押下の 1 秒後に「ダウンロード中」になるので、約 30 秒変わらなければ 1 回だけ押し直し、それでも変わらなければ「ダウンロードが始まりません」で失敗にして次の本へ進む（1 冊あたり 10 分 → 約 1 分）。始まったダウンロードは、これまでどおり 600 秒まで待つ

## [0.18.2] - 2026-12-10

### Fixed

- `kindle-cap-all` の「本を閉じる」がエラー（`AX action AXPress failed (err=-25204)`）を返すと、本が閉じていても失敗にしていたのを直した（#159）。Kindle の応答が遅いと、押下が効いていてもこのエラーが返る。撮り終えた本が「失敗」と記録され（PDF は完成している）、起動時にリーダーを閉じる場面ではバッチごと終了していた。エラーが返ったら画面で確かめ、ライブラリに戻れていれば成功にし、リーダーのままなら押し直す

## [0.18.1] - 2026-12-10

### Fixed

- `kindle-cap-all` が、一覧では未ダウンロードだった本を「ライブラリに見つかりません」で失敗にすることがあったのを直した（#156）。一覧を読んだ後にダウンロードが済んでいた本は 1 回目の押下でそのまま開くが、ダウンロードの完了を一覧で待ち続けていた（リーダーには書籍ボタンが無い）。待っている間にリーダーが開いたら、そのまま撮影に進む

## [0.18.0] - 2026-12-10

### Changed

- 背面撮影（既定の `--background`）は、ページ送りの後に決め打ちで `--wait` 秒待つのをやめ、画面が変わって落ち着いたらすぐ撮るようにした（#149）。これまで 1 枚 1.5 秒のうち 1 秒が待ち時間だった。窓の画素のダイジェストを数十ミリ秒おきに見て、前のページから変わり 0.15 秒変化が無いところで撮る。`--wait` は「変わるのを待つ上限」になり、上限まで変わらなければ末尾かキーの取りこぼしとみなして送り直す。PNG の圧縮と保存は別スレッドに回す
  - 実測（撮影済みの約 100 枚の本 2 冊を撮り直して比較）: 撮影は 1 枚あたり 1.5 秒 → 0.7 秒、1 冊の所要は 205 秒 → 139 秒、221 秒 → 141 秒。撮れた画像は従来の結果と全ページ一致した（1 冊は全画素が一致、もう 1 冊は本文の差が 255 階調中 1 以下）。0.7 秒のうち約 0.2 秒は、下の「遅れて変わるページ」の見張りにかかっている
  - 粗い画像が先に出て後から鮮明になる本に備え、各冊の最初の 5 枚と以後 5 枚に 1 枚は、撮った後も `--wait` 秒たつまで画面を見続ける。遅れて変わったら最後の画面を保存し、その本では落ち着きを待つ時間を延ばす（警告ログを出す）
  - 撮影直前のフックがシートやツールバーを片付けたときは、片付いた後の画面を撮り直す（末尾の次に出る評価ビューをページとして保存しないため）
- `kindle-cap-all` の先頭戻しも同じ方式にした（#149）。1 押下あたり約 1.2 秒（osascript のキー送信 + 待ち 0.5 秒 + screencapture）だったのを、pid 宛てのキーと窓の画素のダイジェストで、変わったらすぐ次へ進む

### Fixed

- `kindle-cap-all` が、表紙の後に番号の無い画面が 8 枚以上続く本を表紙から開いたとき、綴じ方向を決められずに本の末尾まで行ってから戻っていたのを直した（#149）。結果は正しいが、実測 1 冊で先頭戻しに 9 分かかった。番号が出るまで調べる枚数を 8 → 20 にした

## [0.17.1] - 2026-12-10

### Fixed

- `kindle-cap-all` が、macOS の警告ダイアログなど別のアプリの窓が前面に居座ると、本を開けない失敗が 3 冊続いて中断していたのを直した（#151）。その状態では Kindle を前面に出せず、書籍ボタンの押下が必ず選択モードになる。前面化の後に Kindle が実際に前面に出たかを確かめ、出ていなければ 10 秒おきに確かめ直して待つ（警告ログは約 5 分ごと）。ダイアログが閉じられれば、そのまま続きから進む

## [0.17.0] - 2026-12-10

### Added

- `--pdf-gray-levels N`（2 / 4 / 16 / 256）を `kindle-cap` / `kindle-cap-all` / `kindle-cap-pdf` に追加（#146）。色のないページ（文字だけのページ）を N 階調のグレー PNG で PDF に無劣化で埋め込む。文字ページの画素の 99.9% は濃淡だけなのに RGB の JPEG にしていたのが、PDF が大きい主因だった。16 階調なら 1 ページ約 400KB → 約 215KB で、元画像にも近い（PSNR 46.8dB 対 JPEG quality 80 の 41.5dB。JPEG は白地の 2.7% に輪郭のノイズを出すが、こちらは 0）。色のあるページは `--pdf-jpeg-quality` の指定に従う。色の判定は窓のタイトルバー（信号機ボタン）を除いた本文領域で行い、少しでも色（青いリンク文字など）があるページはグレーにしない。実測: 文字だけの新書で PDF が 60%、図やコードの混じる技術同人誌で 78%、色付きの文字が多い本は 99%。PNG は変えない（16 階調にした画像を OCR すると、縦書きページで 0.4〜2.4% の文字が変わったため）

### Changed

- PDF 用のページ変換（JPEG / グレー PNG）をスレッドで並列化した（#146）。1 ページあたり約 0.093 秒 → 約 0.05 秒

## [0.16.10] - 2026-12-09

### Fixed

- `kindle-cap-all` が、ダウンロード中に一覧が並び替わると本を見失って「ライブラリに見つかりません」で失敗していたのを直した（#143）。本を探すときは一覧の先頭から 1 画面ずつスクロールするので、その最中に本が別の位置へ移ると、その 1 回はどの画面にも見つからない。1 回で失敗にせず、2 秒待って探し直す（4 回まで）。一覧の深い位置の本ほど探索に時間がかかって当たりやすく、一括撮影の 65 冊中 2 件（80〜115 冊目）で起きていた。3 冊続くと一括撮影が中断する
- `kindle-cap` / `kindle-cap-all` の窓位置の取得が、System Events の一時的な応答失敗（Kindle は動いているのに「アプリケーションは実行されていません (-600)」）1 回で本 1 冊を失敗にしていたのを直した（#143）。1 秒待って 1 回だけやり直す

## [0.16.9] - 2026-12-09

### Fixed

- `kindle-cap-all` の読書位置の復元が、位置番号の本で成功しているのに「戻そうとしましたが … に着きました」と警告していたのを直した（#140）。位置移動は指定した番号を含む画面に着くが、その画面に表示される番号は 1 画面ぶん手前までずれる。v0.16.8 の許容幅（3）は見開きで 2 ずつ進むページ番号の本が前提で、1 画面で数十進む位置番号の本には狭すぎた（実測: 全 10117 を 310 枚で撮った本で、324 を指定して表示は 290）。許容幅を、撮影終了時の位置を枚数で割った 1 画面ぶんの平均の 2 倍にする

## [0.16.8] - 2026-12-08

### Fixed

- `kindle-cap-all` を Kindle.app 7.71 のリーダーに追従させた（#137）。7.71 では 1 冊目から「1 ページしか撮れていません」で失敗し、本の途中を先頭と誤認する状態だった。実機で 2 冊（178 枚・197 枚）を先頭から末尾まで撮って確認
  - **ツールバーが出ている間ページ送りキーが効かない**。ツールバーはマウスが窓の上端を通ると出て、自然には消えない。撮影の毎ページと先頭戻しの画面比較の前に確かめ、出ていれば Kindle の pid 宛ての Escape で隠す（本の末尾の評価ビューが出ているときは 1 回目の Escape がそちらを閉じるので、消えるまで送る）
  - **ステータス文が現在ページの数字だけ**（`8`）になり、総ページ数が出ない。位置移動の後は移動前の位置も「戻り先の印」として並び、本を閉じても残る。印と現在位置は 1 回の読み取りでは見分けられないので、綴じ方向は「キーを押して画面が変わったとき、消えた番号 → 現れた番号」の増減で決めるようにした（どちらの読み取りにも残る番号は印として無視する）。左キーで分からなければ左端から右キーでも調べる
  - 先頭戻しは画面が 1 回変わらないだけでは端と決めず、2 回続けて変わらないのを待つ
  - ライブラリの書籍ボタンの押下が「開く」ではなく選択モード（7.71 では英語の「Cancel」「Actions」）になることがある。選択を解除し、前面化を長めに待って押し直す（3 回まで）。これまでは未ダウンロードの本だと 600 秒ダウンロードを待ち続けていた
  - 読書位置の復元の確認は、並んだ番号のどれかが目的のページかその少し手前（指定ページを含む画面に着くため）なら成功とする。開いた時点で印が残っている本は現在位置を特定できないので戻さない
  - 撮影後に「撮影終了時の位置」と枚数をログに出す（末尾まで撮れたかを後から確かめる手がかり）
- `kindle-cap` / `kindle-cap-all` の末尾検出が、同じ画面を 1 回撮っただけで終端と決めていたのを直した（#137）。描画の遅れやキーの取りこぼしで本の途中の PDF ができ、`kindle-cap-all` では「撮影済み」として以後スキップされていた。同じ画面が続いたら、待って撮り直し、それでも同じなら次ページキーを送り直して、なお同じときだけ終端とする。待って変わっていた場合はキーを送り直さないのでページは飛ばない

## [0.16.7] - 2026-12-08

### Fixed

- `kindle-cap-all` が Kindle.app 7.71 でライブラリを 1 画面目（29 冊）までしか列挙できず、2 画面目以降の本を開くこともできなかったのを直した（#134）。7.71 でライブラリ下部に付いた「続きを読む」バー（`タイトル, 8%まで読んでいます, 著者`）を書籍ボタンと取り違え、スクロールの足場にしていた（バーにはスクロールのアクションが無く、何も起きない）。書籍ボタンはダウンロード中も含めて必ず value を持ち、バーは持たないので、value の無い AXButton を書籍から外す。実機で 382 冊の列挙を確認

## [0.16.6] - 2026-10-13

### Fixed

- `kindle-cap-all` で「リーダーが開きません」の後、ライブラリの書籍ボタンは見えているのにどの本も「ライブラリに見つかりません」になり、残り全冊が 1 秒ずつ連鎖失敗していたのを直した（#131）。`#127` の「リーダーに残っている」判定をすり抜けるケース。本を開けない失敗が 3 冊続いたらライブラリ側の異常とみなしてループを中断する（再実行で続きから進む）。また `open_book` は書籍ボタンを探す前にもシートを閉じる

## [0.16.5] - 2026-10-12

### Fixed

- `kindle-cap-all` が、初めて開く本でリーダー右上に出るヒントのポップアップ（「勉強に役立つ機能 … お試しください。」+「OK」）を知らず、出ている間はページ送りが効かないので同じページを 4 回撮って「終端」と誤認し、4 ページの PDF を作って次へ進んでいたのを直した（#127）。`dismiss_sheet` が「OK」を押す。さらに「本を閉じる」に失敗して Kindle がリーダーに残ったまま次の本へ進むと、残り全冊が「ライブラリに見つかりません」で 1 秒以内に連鎖失敗していたので、次の本を開く前にリーダーなら閉じ直し、それでも戻れなければループを中断するようにした（再実行で続きから進む）

## [0.16.4] - 2026-10-12

### Fixed

- `book-ocr --page-order auto` の縦書き 2 段連結が、小口（画像幅の外側 8%）にある 60 文字以内の縦書き段落（章名の柱）を上段末尾と誤認して下段の本文に連結していたのを直した（#124）。柱は連結元にも連結先にもならず、本文の左にあっても「段末ではない」判定の邪魔をしない。実書籍（ちょっとしたことでうまくいく 発達障害の人が上手に勉強するための本、83 ページ）で連結 109 件中 26 件が柱で、本文の先頭に章名が混入し `book-epub` の柱除去も効かなくなっていた。`pages/page_NNN.json` は変わらないので、既存の本は `book-ocr --skip-existing` で md を描き直せる（md を消して JSON だけ残す）

## [0.16.3] - 2026-10-11

### Fixed

- `book-ocr --skip-existing` が、`pages/page_NNN.json` はあるが md が無いページを OCR せず markdown だけ描き直すようにした。これまでは md の有無だけで判定していたため、md 生成の前に中断された本（OS自作入門: JSON 300 枚・md 0 枚）を続きから回すと全ページを再 OCR していた（1 時間で 50 枚のやり直し）。JSON が正準（v0.5.0）なので、`YomiTokuEngine.render_from_json` が run_batch と同じ md レンダ worker（読み順の後処理・図の切り出し込み）を既存 JSON に対して回す。どちらも無いページだけ OCR する

## [0.16.2] - 2026-10-11

### Fixed

- `book-epub` が章名の柱を落とすようにした（#109）。柱は書名と一致しないので文字列では見つけられず、`pages/page_NNN.json` の段落の位置で見つける: ページ画像の天（上 8%）にある横書き段落か小口（左右 8%）にある縦書き段落で 60 文字以内のものが、3 ページ以上で同じ文字列なら柱とみなし、そのページの段落から落とす（章の扉や目次で本文として出る同じ文字列は残る）。ページ間の文の再結合も柱を飛ばして境界を探す。撮影済み 4 冊で計測: 発達障害の人が上手に体調管理するための本で章名の柱 7 種 55 回を全部除去し、残った「第N章」は目次と章扉の本物だけ。横書き 3 冊では書名の柱と「Kindle」（v0.16.1 で文字列でも落ちる）以外に該当なし。JSON が無い本は従来どおり

## [0.16.1] - 2026-10-11

### Fixed

- `book-epub` が落とす読み上げノイズを追加（#109）。(1) 書名で始まり副題まで続く柱の 1 行段落（これまでは書名と完全一致のみ。句点・感嘆符・疑問符を含むか、書名の後が 80 文字を超える段落は本文として残す）、(2) Kindle の窓タイトル「Kindle」と読書進捗「15%」だけの段落（背面撮影の切り出しに入ったもの）。撮影済み 4 冊で計測: コードレビューの教科書 256 枚で 236 段落（柱 126・Kindle 73）、実践Claude Code入門 227 枚で 159 段落、基盤モデルとロボットの融合 205 枚で 76 段落を追加で除去、縦書き本は変化なし。ページ間の文の再結合もこれらを飛ばして段落境界を探すようになる
- `book-ocr --page-order auto` の見開き判定で、中央をページ画像の幅から決めるようにした。これまでは OCR 要素の広がりから中央を求めていたため、右ページの余白が広い横書き見開き本で中央が左へずれ、左ページの本文が「中央をまたぐ」と誤認されて見開き判定が外れていた（撮影済み 5 冊の一括 OCR で計測: 基盤モデルとロボットの融合 205 枚中 12 枚、実践Claude Code入門 227 枚中 35 枚しか見開きと判定されていなかった → 画像幅基準で 171 / 219 枚）。横書き本では yomitoku の順が元から左→右なので結果の md は変わらず、`--page-order rtl` を指定した時と縦書き見開きの判定が安定する

## [0.16.0] - 2026-10-11

### Added

- `kindle-cap-all --restore-position/--no-restore-position`（既定 on）：本を開いた直後の読書位置を記録し、撮影後にリーダーの「その他のオプション」→「次の位置No.に移動:」ダイアログで元の位置へ戻してから閉じるようにした。これまでは撮影した本の読書位置が末尾に移り、読みかけの本で困っていた。位置が読めない（表紙）・先頭だった本は戻さず、復元に失敗しても撮影結果は残す。位置番号の本で実測、固定ページの本は未検証

## [0.15.1] - 2026-10-11

### Fixed

- `book-epub --join-pages`：ページ末尾のブロックが 2 行以上に折り返された本文段落（読点を含むか 30 文字以上）のときだけ次ページと結合するようにした。実書籍 93 ページで結合候補 18 組を正解付けしたところ、正しい結合は 5 組（精度 28%）で、誤結合の A 側はほぼ 1 行の小見出し・図キャプションだった。この条件で精度 57%（目次ページを `--skip-pages` で外せば 67%）、再現率 80%。誤結合の害は段落の間が 1 つ消えるだけなので、この水準で既定 on を維持する

## [0.15.0] - 2026-10-11

### Added

- `book-epub --join-pages/--no-join-pages`（既定 on）：ページ末尾で切れた文を次ページ先頭の段落と連結してから EPUB を組み立てるようにした。ページをまたぐ文が段落ごと割れ、読み上げ（Kindle の Assistive Reader）でページ境界ごとに不自然に途切れていたため。終端記号で終わる段落、見出し・字下げ・箇条書き・開き括弧で始まる段落、数字と記号だけのブロック、`--skip-pages` で間が抜けたページの組は連結しない。EPUB 変換時に落ちるノンブル・柱・1 文字段落は飛ばして、その内側の段落同士をつなぐ。実書籍 93 ページで 18 組が連結された。`pages/*.md` は変更しない

### Fixed

- `book-epub`：1 文字だけの段落を落とす処理が、複数行段落の最終行が 1 文字のときにその行まで落としていた（MULTILINE の `^` が段落途中の行頭にも当たっていた）。段落先頭を文字列先頭か空行の直後に限定し、文字列末尾に改行が無い単独 1 文字段落も落とすようにした（#107 の実データ確認で判明）

## [0.14.0] - 2026-10-11

### Changed

- docs: README を v0.8.0〜v0.13.1 の挙動に合わせて整合した。「仕組み」「既知の制約」「環境依存の補足」を背面撮影（`--background`）前提に直し、進捗表示の分母・ログ系オプション・同期シート自動クローズ・`book-epub` の 1 文字段落除去・`--page-order` の再 OCR 注意・読み順レポートへのリンクを追記
- `book-epub`：読み上げの邪魔になる段落を EPUB 本文から落とすようにした。対象は空行で区切られた 2〜4 桁の数字（半角・全角）だけの段落（ノンブルや原本目次のページ番号）と、書名と完全一致する段落（ページ上端の柱）。見出し・表・リスト・HTML 行は対象外。実書籍 93 ページで落ちるのは数字段落 112 件で、本文の文は含まれないことを目視で確認した。ルビ（読みがなが短いかな段落として挟まる現象）は同書で該当が見つからなかったため扱わない

## [0.13.1] - 2026-10-11

### Fixed

- `book-ocr --page-order`：縦書き 2 段組の段落連結で、下段の先頭が箇条書き記号（`○` `●` `・` など）や開き括弧で始まる段落は文の続きではないので連結しないようにした。実書籍 93 ページの連結候補 139 件を抽出して目視したところ、誤連結はすべて `○` で始まる箇条書き項目だった（issue #95）

## [0.13.0] - 2026-10-11

### Changed

- `book-ocr --page-order`：縦書き本文の半面で、本文のどの段落よりも上にある見出し（ページ大見出し）をその半面の先頭に移すようにした。yomitoku はページ大見出しに遅い order を付けることがあり、本文 5 段落目の後に `# 見出し` が出ていた。横書き本文の半面は多段組で順序自体が崩れていることが多く、見出しだけ動かしても良くならないので触らない（issue #95 のフォローアップ）

## [0.12.0] - 2026-10-11

### Changed

- `book-ocr --page-order auto|rtl|ltr|off`（既定 `auto`）：見開きキャプチャで、片方のページを全部読んでからもう片方へ進むように markdown の段落順を直し、縦書きが上下 2 段に組まれたページで上段末尾（句点なし）と下段先頭（字下げなし）に割れた段落を連結するようにした。yomitoku の `--reading_order` は画像全体を上下の帯で読むため「右上段 → 左ページ → 右下段」の順になり文が途中で切れていた（`docs/ocr-bench/2026-10-11-reading-order.md`）。右ページ先か左ページ先かは半面ごとの縦書き比率で自動判定（縦書きの本は右先）。`pages/page_NNN.json` は変更せず、md レンダの直前にメモリ上で適用する。既存の md を作り直すには `--skip-existing` を外して再実行（再 OCR）が必要。従来の順にしたい場合は `--page-order off`。`index.json` の `ocr_settings` に `page_order` を記録する（issue #95）

## [0.11.0] - 2026-10-11

### Changed

- `book-epub`：空行で囲まれた 1 文字だけの段落（縦書きの装飾見出し「解決法」が「決」「法」に割れたものや、図中ラベルの OCR ゴミ）を XHTML 変換時に落とすようにした。実書籍 93 ページで 107 行が該当し、すべて本文ではなかった。`pages/*.md` は変更しない（issue #68）
- docs: OCR 品質改善の実験レポート `docs/ocr-bench/2026-10-11-reading-order.md` を追加。`--reading_order` と lite モデルは読み順の分断・目次断片・装飾文字のいずれにも効かず、OCR 設定は現状のまま確定（issue #68）

## [0.10.0] - 2026-10-11

### Fixed

- `kindle-cap-all`：背面撮影（v0.9.0）中にユーザーが別のアプリを前面にしていると、次の本を開く・閉じる操作の AXPress が「開く」ではなくライブラリの選択モードになり `リーダーが開きません` で失敗していた。書籍ボタンを押す直前と本を閉じる直前に Kindle を前面に出し、選択モードになっていれば「キャンセル」で戻すようにした（issue #84）

### Added

- `book-epub --skip-pages SPEC`（例: `4-9,48`）：EPUB に入れないページを指定できるようにした。原本の目次ページはページ番号が孤立した段落として並び、読み上げの邪魔になるため（issue #68）。存在しないページを指定すると警告、全ページを外すとエラー

## [0.9.1] - 2026-10-11

### Fixed

- 本を開いた直後に出る読書位置の同期シート（「最新の位置に移動」「位置Nに戻る」）がページ画像の下部に写り込んでいた。シートのハンドルは「閉じる」と名乗るが AXPress では消えず、Kindle の pid 宛てに Escape を送ると消えるので `dismiss_sheet` にその経路を追加した。`kindle-cap`（単体）にも各ページ撮影直前にシートを閉じる hook を入れた（これまでは `kindle-cap-all` だけが見ていた）。アクセシビリティ権限が無い場合は一度だけ警告して撮影は続ける（issue #86）

## [0.9.0] - 2026-10-11

### Added

- `kindle-cap` / `kindle-cap-all --background`（既定）：撮影中に Kindle を前面に出さなくなった。`screencapture -R`（画面領域）の代わりに窓 ID 指定の `CGWindowListCreateImage`、`System Events key code`（前面アプリ宛て）の代わりに pid 宛ての `CGEventPostToPid` を使うので、Kindle の窓を他の窓の裏に置いたまま Mac で別の作業をしながら回せる。毎ページの `activate` とマウス退避も無くなった。窓を隠す（Cmd+H）・最小化する・別のデスクトップに移すと撮れないので、その間は失敗にせず警告を出して表示されるまで待つ。`kindle-cap-all` では本を開く・先頭に戻す・閉じる工程だけ従来どおり一瞬前面に出る（ライブラリの AXPress は前面でないと選択モードになるため）。従来の挙動は `--foreground`（issue #84）

## [0.8.0] - 2026-10-11

### Changed

- **breaking**: `kindle-cap` の `--pages`（必須）と `--auto-stop` を廃止し、`kindle-cap-all` と同じ `--max-pages`（既定 3000）に統一した。書籍末尾の自動検出（同一ページが 2 回続いたら停止）は常時 on になり、ページ数を事前に調べて指定する必要がなくなった。`--max-pages` は終端検出が効かなかったときの保険で、上限に達して止まった場合は「書籍末尾は未検出」と警告を出す（終端で止まったのか上限で切れたのかを後から区別できるようにするため。`--pages 1000` で撮った書籍が実は 1000 ページ超だった事例があった）。旧フラグを渡すとエラーになるので、シェル履歴や `&&` 連結スクリプトの `--pages N --auto-stop` を削除すること

## [0.7.0] - 2026-10-10

### Added

- `kindle-cap-all`：Kindle.app のライブラリにある書籍を一括でキャプチャする新コマンド。本を 1 冊ずつ手で開いて 1 ページ目を出す準備が不要になった。ライブラリ画面をアクセシビリティ API（PyObjC）で読み取って書籍を列挙し、順に「開く（未ダウンロードならダウンロード）→ 前ページキーで先頭まで戻す → `--auto-stop` 相当で全ページ撮影 → PDF → 閉じる」を回す。綴じ方向はリーダーのステータス文（`N ページ中の M ページ目`）と画面ハッシュから自動判定。既に `output/<書籍名>.pdf` がある本は飛ばすので再実行で続きから進む。`--list` で対象の確認、`--only` / `--limit` / `--include-pdf` で絞り込み。サンプル本（挙動が違う）とシリーズ（`巻`。漫画などで、方針として対象外）は飛ばす
- 依存に `pyobjc-framework-ApplicationServices` / `pyobjc-framework-Quartz`（macOS のみ）を追加

## [0.6.1] - 2026-10-10

### Changed

- `book-ocr --searchable-pdf`：テキスト層の描画を語ごとの `TextWriter` から「縦横の向きが同じ連続する語の run」ごとにまとめ、1000 ページの所要時間を 136 秒 → 68 秒、出力サイズの増分を 28MB → 7MB に減らした。抽出順・座標は変わらない（issue #70）

## [0.6.0] - 2026-10-10

### Added

- `book_ocr.exporters.searchable_pdf`：OCR の生 JSON（`pages/page_NNN.json`）から、kindle-cap が作った画像 PDF に不可視テキスト層を重ねてコピー・検索できる PDF を作る exporter を追加（issue #70）。yomitoku 標準の `create_searchable_pdf` は語の 15〜20% を落とし、縦書きを全角化（「6時半」→「６時半」）して 1 文字ずつ描くため使わず、全 `words[]` をそれぞれの矩形に語単位で描く。段落・図・表は読み順の決定にだけ使う。PDF を作り直さないので画像の再エンコードが無く、出力は元 PDF + 数十 KB。CLI からの呼び出しは次の PR
- 依存に `pymupdf` を追加（AGPL。個人利用 CLI のため許容）
- `book-ocr --searchable-pdf`：上記 exporter を CLI から使えるようにした。`output/<book>.pdf` に不可視テキスト層を重ねて `<out_dir>/<title>.searchable.pdf` を書く。`--skip-existing` と併用すれば既存 JSON から再 OCR なしで PDF だけ作り直せる。JSON の無いページ（v0.5.0 より前に OCR したページ）は無言で再 OCR せず、ページ番号を列挙して警告する。元 PDF が無ければ PNG から画像 PDF を組む。`--source-pdf PATH` で元 PDF を差し替え可能。`index.json` に `searchable_pdf` キーを additive に記録し、ディスク容量の事前チェックに元 PDF 分を上乗せする（issue #70）

- `kindle-cap --crop-top N`：撮影矩形の上端から N 論理ポイントを削る。System Events が返すウィンドウ frame はタイトルバー（信号機ボタン）を含むため、固定型書籍ではページ画像上端にボタンが写り込んでいた。既定値 0 で従来と同じ挙動。`--dry-run` / `--auto-direction` の試写にも同じ crop が適用される。`CaptureConfig.crop_top` と純粋関数 `kindle_cap.capture.crop_top(geom, points)` を追加（issue #69）

### Changed

- `kindle-cap`：orchestrator が投げる `ValueError`（`crop_top` がウィンドウ高さ以上など）を traceback ではなく `logger.error` + exit 1 で表示するようにした（issue #69）

## [0.5.0] - 2026-09-13

### Added

- `book-ocr`: OCR の生 JSON を `pages/page_NNN.json` に保存するようになった。`index.json` の `pages[]` にも `json` キーが additive に載る。文字単位の座標 (`words[].points`) と縦横の向きを含むので、ここから透明テキストレイヤーつき PDF を作れる（issue #70 の準備）。既存 JSON があれば再 OCR なしで後段の成果物を作り直せる

### Changed

- `book-ocr`: yomitoku の呼び出しを `-f md` から `-f json` に変更し、markdown は保存した JSON から生成するようにした。**出力される `pages/*.md` と `figures/*.png` は従来とバイト一致**（実書籍 11 ページで md 11/11・figure 21/21 を検証済み）なので、`book-epub` を含む下流への影響はない（issue #70）
- `book-ocr`: markdown 生成を `md_render_worker` として別プロセスに分離した。本体プロセスが yomitoku を import しなくなり、`yomitoku_bin` で隔離 venv を指す運用もそのまま保てる（issue #70）
- `book-ocr`: ディスク容量の事前チェックに JSON 出力分（100KB/ページ）を加算するようにした。JSON はチャンクをまたいで蓄積されるため、`--chunk-size` の指定に関わらず全ページ分を見積もる（issue #70）
- **breaking**: `ocr` extra の yomitoku 要件を `>=0.4` から `>=0.12,<1` に変更。markdown 生成が yomitoku の内部 API（`DocumentAnalyzerSchema` / `convert_markdown`）に直接依存するため。0.11 以前を使っている場合は `uv sync --extra ocr` で更新が必要（issue #70）

## [0.4.0] - 2026-07-29

### Added

- `book-epub`: 新コマンド。`book-ocr` の成果物（`pages/*.md` + `figures/`）から読み上げ可能な図表入り EPUB 3 を生成する

### Changed

- `book-ocr`: 図表切り出し（`--figure/--no-figure`、デフォルト有効）。図画像を `figures/` に保存し md に参照埋め込み（既存デフォルト挙動の変更）

## [0.3.0] - 2026-05-22

### Added

- `kindle-cap` / `kindle-cap-pdf` に `--verbose` (`-v`) / `--quiet` (`-q`) / `--log-file PATH` CLI オプション。それぞれ DEBUG レベル有効化 / WARNING 以上のみ出力 / ログをファイルにも記録（issue #62）
- `logging` モジュール導入（`kindle_cap` パッケージ全体）。フォーマット: `%(asctime)s %(levelname)-7s %(name)s: %(message)s`。`StreamHandler` (stderr) + optional `FileHandler` でレベル別に出力（issue #62）
- 新規 custom exception 3 種: `kindle_cap.window.WindowGeometryError` / `kindle_cap.window.KindleActivationError` / `kindle_cap.keys.KeystrokeError`。いずれも `RuntimeError` サブクラス。subprocess osascript の失敗時、`subprocess.CalledProcessError` を捕捉して stderr 込みの具体的メッセージで raise する（issue #62）

### Changed

- `kindle_cap.window.activate_kindle` / `kindle_cap.keys.send_next_page` で `capture_output=True` を有効化し、`subprocess.CalledProcessError` 発生時に stderr を例外メッセージ + `logger.error` に含めるようにした。従来は stderr が握り潰されており、`exit 1` しか Traceback に残らなかった（issue #62）
- `kindle_cap.window.get_window_geometry`: `subprocess.CalledProcessError` 発生時に `WindowGeometryError` (stderr 込み) で raise するように変更。`_parse_geometry_output` が投げていた `RuntimeError` も `WindowGeometryError` に統一（issue #62）
- `kindle_cap.preflight._run_oscript`: 失敗時に stderr を `logger.debug` に残してから例外を再送出（`_can_send_keystrokes` の stderr 判定経路は維持、issue #62）
- `kindle_cap.orchestrator._capture_book` のループ内で撮影 step が失敗したとき、`logger.exception` で `page N/M` + `captured so far: K` + `out_dir` を context として記録してから例外を再送出するように変更。2000 ページ撮影のような長時間ジョブで途中失敗したときの原因特定が容易になる（issue #62）
- `kindle-cap` / `kindle-cap-pdf` の進捗 / 完了メッセージを `print()` から `logger.info` 経由に移行。`--quiet` で抑制可能。エラー表示も `typer.echo("[エラー] ...", err=True)` から `logger.error` に統一（issue #62）

## [0.2.1] - 2026-05-22

### Fixed

- `--auto-direction` 経路で起点フレーム（表紙）が出力 PNG / PDF に含まれず欠落していた不具合を修正。`detect_direction()` が表紙を `_origin.png` として撮影したあと `finally` で削除し、probe direction で進めた後のフレームを `page_001.png..page_003.png` として保存していたのが原因。表紙を `page_001.png` として保持し、probe を `page_002.png..page_004.png` に変更。fallback 経路 (probe 無反応 → 逆方向 verify) でも `page_001.png` を表紙、`page_002.png` を verify として残す。「`page_001.png` のハッシュが起点フレームと一致する」という振る舞いベースのテストが欠落していたためレビューを素通りしていた点もテストで補強した (issue #59)

## [0.2.0] - 2026-05-20

### Added

- `--auto-direction`：表紙起点で試写し、ページ綴じ方向（rtl/ltr）を自動判定。試写 3 枚は本番に流用するため重複撮影しない（issue #15）
- 開発者向けドキュメント（`CHANGELOG.md`、`CONTRIBUTING.md`）
- GitHub の Issue / Pull Request テンプレート（`.github/`）
- `kindle_cap.pdf.PdfBuildError` 例外：`build_pdf` がディスク容量不足など予測可能な要因で失敗したことを表す
- `book_ocr.engines.yomitoku.YomiTokuEngine.timeout_sec`（デフォルト 1800 秒）：yomitoku がハングしたときに `RuntimeError` で抜けるための上限時間
- `book_ocr.cli.run_ocr_pipeline(book_dir, ..., engine=...)`：CLI から分離した OCR パイプライン公開関数。テストや組み込み利用で `engine` を注入できる
- `book_ocr.engines.yomitoku.YomiTokuEngine.chunk_size` および `book-ocr --chunk-size N` CLI オプション：ページを N 枚ずつ分割して **複数 subprocess で順次 OCR**。巨大本での timeout 回避と、batch size 増大に伴う per-page 時間悪化（10p: 13s/p → 50p: 19s/p の実測差）を回避する。`None`（デフォルト）は従来通り全 PNG を 1 subprocess に渡す（issue #36）
- `book-ocr --timeout-sec N` CLI オプション：yomitoku subprocess 1 回の timeout を秒単位で指定（デフォルト 1800.0）。chunked 実行時は 1 chunk あたりの上限。巨大本で延長が必要なケースに対応（issue #37）
- `index.json` に再現性・トラブルシュート用メタを additive に追加（issue #40）：
  - `ocr_engine_version`：実行時の yomitoku バージョン（`importlib.metadata` 由来、未取得時は `"unknown"`）
  - `ocr_settings`：`device`, `reading_order`, `ignore_meta`, `chunk_size`, `timeout_sec` の設定値
  - `ocr_runtime`：`started_at`, `finished_at`, `duration_sec`（`time.perf_counter()` 由来）
- `OCREngine` Protocol に `version: str` と `settings: dict[str, Any]` プロパティを追加（issue #40）
- `book-ocr --start-page N` / `--end-page M` CLI オプション：1-indexed inclusive で OCR 対象範囲を絞れる。失敗後の局所再走 (chunked 実行と組み合わせた retry や、巨大本の段階的処理) に有効（issue #39）
- `book-ocr --progress` / `--no-progress` CLI オプション + `YomiTokuEngine.progress`：chunked 実行時に `tqdm` で chunk 単位の進捗を stderr に表示。chunk 数 < 2 や非 tty 環境では自動的に無効化（issue #38）
- `tqdm>=4.0` を base 依存に追加（chunked 進捗表示で必要、CI でも常時入手するため `[ocr]` extra ではなく base に置く）
- `book-ocr --skip-existing` CLI オプション + `book_ocr.cli.run_ocr_pipeline(..., skip_existing=True)`：既存 `pages/page_NNN.md` があるページは OCR をスキップ。失敗後 chunk 単位 retry を高速化。空ファイルは missing 扱いで再 OCR される。既存 md 先頭の `<!-- page:NNN -->` プレフィクスは render_page_md と対称に剥がして PageText を再構成する（issue #41）
- `--pdf-jpeg-quality N` CLI オプション (`kindle-cap` / `kindle-cap-pdf` 双方) + `CaptureConfig.pdf_jpeg_quality` + `build_pdf(..., jpeg_quality=N)`：PDF 埋め込み画像を JPEG quality N (1-100) で再圧縮。未指定時は従来通り lossless PNG 埋め込み。テキスト書籍では quality 80 程度で同解像度のまま PDF サイズが ~1/10 になる (issue #50)
- `kindle-cap-pdf --progress` / `--no-progress` CLI オプション：JPEG 変換進捗を `tqdm` で stderr に表示。非 tty 環境では自動的に無効化（issue #53）
- `book-ocr` 起動時のディスク容量 preflight チェック：入力 PNG × 1.5 のマージンで `out_dir` / tempdir の残量を確認し、不足時は `PreflightError` で早期 exit。`--ignore-disk-check` でバイパス可能（issue #48）

### Changed

- **breaking**: `book_ocr.cli._run()` を削除。テスト/プログラム組み込みでエンジンを差し替えたい場合は新設の `book_ocr.cli.run_ocr_pipeline(book_dir, ..., engine=...)` を使う（issue #24）
- **breaking**: `book_ocr.protocols.OCREngine` から `@runtime_checkable` を削除。Protocol 適合は静的型 (`mypy`) で担保し、`isinstance(obj, OCREngine)` は使わない（issue #24）
- `book_ocr.engines.yomitoku._collect_pages` の `input_dir_name` 引数を削除し、モジュール定数 `_INPUT_DIR_NAME = "input"` に統一（issue #24）
- `book_ocr` パッケージに `py.typed` marker を追加。下流プロジェクトおよび当リポジトリの `tests/` で `book_ocr.*` の型情報が認識されるようになる（issue #11）

### Fixed

- `kindle-cap-pdf`: 1000 ページを超える書籍で PDF のページ順序が破綻していたのを修正。`sorted(directory.glob("page_*.png"))` が辞書順だったため、`page_1000.png` (4 桁) が `page_101.png` (3 桁) より前に挿入されていた。例: 1453 ページ書籍では PDF 最終ページが `page_999.png` で終わり、本来の最終 `page_1453.png` は中盤に紛れていた。`page_NNN` の数値で sort するように修正
- ディスク容量不足 (`ENOSPC`) で PDF 生成が失敗したときに生 traceback を露出していたのを改修。`PdfBuildError` を raise し、CLI で日本語の説明的メッセージ + exit 1 で終了する。部分書き込みされた PDF は削除し、PNG は保持して `kindle-cap-pdf` で再生成可能 (issue #19)
- `docs/ocr-bench/2026-04-28.md` の markdownlint 警告 5 件 (MD040 / MD032 / MD036) を解消 (issue #20)
- `book_ocr.engines.yomitoku.YomiTokuEngine`：yomitoku subprocess の stderr 握り潰しと timeout 未設定を改修。非ゼロ exit / timeout 双方で `stdout`/`stderr`/`exit code` を含む `RuntimeError` を raise (issue #21)
- `tests/integration/test_book_ocr_yomitoku.py` の yomitoku 不要なテスト 3 件を `tests/unit/test_book_ocr_engine.py` に移動して CI 実行対象に (issue #22)

## [0.1.0] - 2026-04-25

### Added

- 初リリース。macOS の Amazon Kindle で表示中の書籍をページ送り＋スクリーンショット自動化で 1 冊分の PDF にまとめる CLI ツール `kindle-cap`
- `--auto-stop`：連続する 2 ページが同一なら書籍末尾と判断して自動停止（リフロー型でページ数が読めない書籍に有効）
- `--dry-run`：1 枚だけ撮影して位置確認、PDF は作らない
- `--keep-png / --no-keep-png`：中間 PNG の保持を選択
- `kindle-cap-pdf <DIR>` 副コマンド：既存 PNG ディレクトリから PDF だけ再生成
- 進捗表示（`[i/N] capturing page`）
- `img2pdf` のストリーム出力で 1000+ ページでもメモリ消費が一定
- アクセシビリティ権限欠如やウィンドウ無しの preflight チェック
- マルチディスプレイ対応（仮想スクリーン座標系で動作、純粋関数レベルでテスト済）
- 開発基盤：`ruff`（lint + format）、`mypy --strict`（src/）、`pre-commit`、CI（macos-latest + Python 3.12 + uv）

### Notes

- 個人利用前提。Kindle DRM の回避目的ではなく、購入済み書籍を別環境（タブレット閲覧、後段の OCR）に流す入力素材生成のためのツール
- 設計ドキュメント：`docs/superpowers/specs/2026-04-25-kindle-screenshot-design.md`

[Unreleased]: https://github.com/padawansato/kindle-cap/compare/v0.16.6...HEAD
[0.16.6]: https://github.com/padawansato/kindle-cap/compare/v0.16.5...v0.16.6
[0.16.5]: https://github.com/padawansato/kindle-cap/compare/v0.16.4...v0.16.5
[0.16.4]: https://github.com/padawansato/kindle-cap/compare/v0.16.3...v0.16.4
[0.16.3]: https://github.com/padawansato/kindle-cap/compare/v0.16.2...v0.16.3
[0.16.2]: https://github.com/padawansato/kindle-cap/compare/v0.16.1...v0.16.2
[0.16.1]: https://github.com/padawansato/kindle-cap/compare/v0.16.0...v0.16.1
[0.16.0]: https://github.com/padawansato/kindle-cap/compare/v0.15.1...v0.16.0
[0.15.1]: https://github.com/padawansato/kindle-cap/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/padawansato/kindle-cap/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/padawansato/kindle-cap/compare/v0.13.1...v0.14.0
[0.13.1]: https://github.com/padawansato/kindle-cap/compare/v0.13.0...v0.13.1
[0.13.0]: https://github.com/padawansato/kindle-cap/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/padawansato/kindle-cap/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/padawansato/kindle-cap/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/padawansato/kindle-cap/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/padawansato/kindle-cap/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/padawansato/kindle-cap/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/padawansato/kindle-cap/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/padawansato/kindle-cap/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/padawansato/kindle-cap/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/padawansato/kindle-cap/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/padawansato/kindle-cap/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/padawansato/kindle-cap/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/padawansato/kindle-cap/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/padawansato/kindle-cap/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/padawansato/kindle-cap/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/padawansato/kindle-cap/releases/tag/v0.1.0
