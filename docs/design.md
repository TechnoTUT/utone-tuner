# PA オートチューン 設計

- ステータス: 草案
- 更新日: 2026-12-05
- 次の作業: soundcraft-api の実装

## 1. 目的

このプロジェクトは、会場の音響特性をフラットにする作業を自動化する。

現在、この作業は Notion の手順書「Room EQ Wizard（REW）を用いた音響最適化」に沿って手作業で行っている。担当者は REW で測定し、REW の Optimise Gains で補正値を計算し、その値を Ui12 のグラフィック EQ（GEQ）に手で入力する。

本ツールは、この手順の全体を自動で実行する。

1. 事前準備: 測定しない出力をミュートし、EQ をフラットにし、測定音量を調整する。
2. 測定: スピーカーの周波数特性を測る。
3. 補正値の計算: GEQ の 31 バンドのゲインを決める。
4. 反映: 計算したゲインを Ui12 に書き込む。
5. 検証: 再測定し、必要なら 3〜5 を繰り返す。

フラットな状態は、音作りの基準になる。ジャンルやイベントに合わせた音作りは、これまでどおり人が行う。

あわせて、ミキサーを操作するコードを `soundcraft-ui-mcp` から切り出し、HTTP API（`soundcraft-api`）にする。MCP サーバーと本ツールは、どちらもこの API を通してミキサーを操作する。

### 範囲外（v1）

- k8s へのデプロイ。ただし、後から追加できる構成にする（§7）。
- サブウーファーとメインスピーカーの時間・位相の調整。
- 入力チャンネルのパラメトリック EQ の調整。
- 絶対音圧のキャリブレーション。測定マイクにキャリブレーションファイルがないため。

## 2. 全体構成

```
                       HTTP (REST + WebSocket)
 soundcraft-ui-mcp ──┐
                     ├──▶ soundcraft-api ──WebSocket (SETD^path^value)──▶ Ui12 (192.168.12.22)
 utone-tuner ────────┘    （ミキサーに接続する唯一のプロセス）
     │
     └─ USB ─ Volt 2 ─ Monitor Out ─▶ Ui12 CH 7/8 ─▶ Master / AUX ─▶ スピーカー
                 ▲
                 └─ XLR ─ 測定マイク
```

| リポジトリ | 役割 | submodule |
| --- | --- | --- |
| `TechnoTUT/soundcraft-api`（新規） | HTTP サーバーと Python クライアント。サーバーはミキサーへの接続、状態のミラー、ランプ、安全機構を持つ | `mock/`: soundcraft-ui-mock |
| `TechnoTUT/soundcraft-ui-mcp` | MCP ツールの呼び出しを API の呼び出しに変換する | `soundcraft-api/` |
| `TechnoTUT/utone-tuner`（本リポジトリ） | 測定、解析、GEQ の最適化、反映 | `soundcraft-api/` |

### 設計の方針

- **ミキサーに接続するプロセスは 1 つにする。** ランプは状態を持つ。サーバーは、ランプの現在値と「人が同じつまみを動かしたか」を記憶している。2 つのプロセスが同時に接続すると、互いの書き込みを人の操作と誤認する。
- **安全機構は API サーバーに置く。** 安全機構とは、ブーストをゆっくり上げること、上限を超える操作に `confirm` を求めること、人の操作を優先することを指す。サーバーに置けば、どのクライアントから操作しても同じ安全性が保たれる。
- **他のリポジトリは git submodule で参照する。** submodule は uv の path 依存として取り込む。

  ```toml
  [tool.uv.sources]
  soundcraft-api = { path = "soundcraft-api", editable = true }
  ```

## 3. soundcraft-api

### 3.1 パッケージ構成

```
soundcraft-api/
├ src/soundcraft_api/
│ ├ core/      mixer.py protocol.py converters.py meters.py paths.py safety.py controller.py config.py
│ │            （soundcraft-ui-mcp から移す。挙動は変えない）
│ ├ server/    app.py（FastAPI）, stream.py（WebSocket）, auth.py, __main__.py
│ ├ client/    Client（同期）, AsyncClient（非同期）, errors.py
│ └ models.py  サーバーとクライアントが共有するリクエストの型（pydantic）
├ mock/        submodule: soundcraft-ui-mock
├ tests/
└ scripts/smoke.py
```

クライアントとサーバーで依存を分ける。MCP と tuner はクライアントだけを使うので、サーバーの依存をインストールしなくてよい。

| インストール | 依存 | 利用者 |
| --- | --- | --- |
| `soundcraft-api` | httpx, pydantic, websockets | クライアント（MCP、tuner） |
| `soundcraft-api[server]` | 上記に加えて fastapi, uvicorn | サーバー |

サーバーには FastAPI を使う。FastAPI は OpenAPI 仕様と `/docs` を自動で生成するので、部員がブラウザで API を確認し、試せる。

### 3.2 起動と設定

```bash
uv run soundcraft-api                                     # http://127.0.0.1:8180、認証なし
SOUNDCRAFT_API_TOKEN=xxxx uv run soundcraft-api --host 0.0.0.0
```

設定は環境変数で与える。CLI 引数を指定すると、環境変数より優先する。安全機構の変数は、現在の MCP と同じ名前を引き継ぐ。

| 変数 | 既定値 | 説明 |
| --- | --- | --- |
| `MIXER_IP` | `192.168.12.22` | ミキサーのアドレス。`host:port` の形も使える（mock は `127.0.0.1:8080`） |
| `SOUNDCRAFT_API_HOST` | `127.0.0.1` | 待ち受けるアドレス |
| `SOUNDCRAFT_API_PORT` | `8180` | 待ち受けるポート。MCP の HTTP の既定ポート（8000）と重ならないようにした |
| `SOUNDCRAFT_API_TOKEN` | なし | Bearer トークン |
| `SOUNDCRAFT_API_NO_AUTH` | 未設定 | `1` にすると、localhost 以外のアドレスでも認証なしで待ち受ける |
| `MAX_FADER_DB` など | 現在と同じ | `MAX_AUX_SEND_DB` `MAX_EQ_BOOST_DB` `RAISE_RATE_DB_PER_SEC` `RAMP_FLOOR_DB` `QUIET_ZONE_DB` `QUIET_ZONE_MULTIPLIER` `DYN_RAISE_RATE_PER_SEC` |

認証の規則は現在の MCP と同じにする。

- localhost で待ち受けるときは、認証を求めない。
- それ以外のアドレスで待ち受けるときは、トークンと `NO_AUTH` のどちらかを必ず指定する。
- 両方を指定した場合は、起動を拒否する。

### 3.3 HTTP API（v1）

チャンネルはパスの `{type}/{n}` で指定する。`type` は `input` `line` `player` `fx` `sub` `aux` のいずれかで、`n` は 1 から数える。マスターは `master` と書く。ステレオリンクしたチャンネルを操作すると、ペアのチャンネルにも同じ操作を適用する（現在と同じ）。

| メソッドとパス | 対応する MCP ツール | 内容 |
| --- | --- | --- |
| `GET /healthz` | — | ミキサーに接続しているか |
| `GET /v1/status` | `mixer_status` | 接続と同期の状態、機種、ファームウェア、実行中のフェード |
| `POST /v1/reconnect` | `mixer_reconnect` | ミキサーに接続し直す |
| `GET /v1/overview` | `get_mixer_overview` | 全チャンネルの概要 |
| `GET /v1/channels/{type}/{n}` | `get_channel` | 1 チャンネルの詳細 |
| `PUT /v1/channels/{type}/{n}/fader` | `set_fader` | `db` または `delta_db`、`fade_sec`、`confirm` |
| `PUT /v1/channels/{type}/{n}/mute` | `set_mute` | `muted` |
| `PUT /v1/channels/{type}/{n}/solo` | `set_solo` | `solo` |
| `PUT /v1/channels/{type}/{n}/pan` | `set_pan` | `pan` |
| `GET /v1/aux/{bus}` | `get_aux_mix` | AUX ミックス |
| `PUT /v1/aux/{bus}/sends/{type}/{n}` | `set_aux_send` | `db` または `delta_db`、`confirm` |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/mute` | `set_aux_send_mute` | `muted` |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/pan` | `set_aux_send_pan` | `pan` |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/tap` | `set_aux_send_tap` | `mode` |
| `GET /v1/channels/{type}/{n}/eq` | `get_eq` | 4 バンド EQ と HPF |
| `PUT /v1/channels/{type}/{n}/eq/bands/{band}` | `set_eq_band` | `gain_db` `frequency_hz` `q` `confirm` |
| `PUT /v1/channels/{type}/{n}/eq/bypass` | `set_eq_bypass` | `bypass` |
| `PUT /v1/channels/{type}/{n}/hpf` | `set_hpf` | `frequency_hz`（`null` で無効） |
| `GET /v1/channels/{type}/{n}/dynamics` | `get_dynamics` | コンプレッサーとゲート |
| `PUT /v1/channels/{type}/{n}/dynamics/compressor` | `set_compressor` | 内部値（0〜1） |
| `PUT /v1/channels/{type}/{n}/dynamics/gate` | `set_gate` | 内部値（0〜1）、`enabled` |
| `PUT /v1/channels/{type}/{n}/dynamics/bypass` | `set_dynamics_bypass` | `section` `bypass` |
| `GET /v1/meters` | `get_meters` | 最新のメーター値（dB） |
| `GET /v1/spectrum` | `get_spectrum` | RTA を 31 バンドにまとめた値 |
| `GET /v1/geq/{target}` | `get_graphic_eq` | `target` は `master` または `aux1`〜`aux4` |
| `PUT /v1/geq/{target}/bands/{band}` | `set_graphic_eq_band` | `gain_db` `side` `confirm` |
| `PUT /v1/geq/{target}` | （新規） | 31 バンドを一度に設定する。`gains_db`（31 個）`side` `confirm` |
| `POST /v1/geq/{target}/reset` | `reset_graphic_eq` | `confirm: true` が必要 |
| `PUT /v1/geq/{target}/bypass` | `set_graphic_eq_bypass` | `bypass` |
| `GET /v1/fades` | （新規） | 実行中のフェードと、最近終わったフェード |
| `DELETE /v1/fades` | `stop_fades` | すべてのフェードをその場で止める |
| `WS /v1/stream?topics=meters,rta,state,fades` | （新規） | メーター、RTA、状態の変化、フェードの進み具合を送り続ける |

GEQ の一括設定も、1 バンドずつの設定と同じ規則に従う。カットはすぐに反映し、ブーストはランプでゆっくり上げる。

レスポンスの本文は、現在の MCP ツールが返す dict をそのまま JSON にしたものとする。こうすれば、MCP の出力が変わらない。

エラーは `{"error": {"code": "...", "message": "..."}}` の形で返す。

| HTTP | `code` | 原因 |
| --- | --- | --- |
| 400 | `invalid_argument` | 引数が不正（`ValueError`） |
| 400 | `invalid_address` | 存在しないチャンネルやバンド（`AddressError`） |
| 401 | `unauthorized` | トークンがない、または違う |
| 409 | `confirm_required` | 安全上限を超えた（`SafetyError`）。`confirm=true` を付ければ実行できる |
| 503 | `mixer_not_ready` | ミキサーに接続していない（`MixerNotReady`） |

### 3.4 Python クライアント

同期版（`Client`）と非同期版（`AsyncClient`）を、同じメソッド名で提供する。tuner は numpy の計算が中心なので同期版を使う。MCP サーバーは asyncio で動くので非同期版を使う。

```python
from soundcraft_api.client import Client

api = Client("http://127.0.0.1:8180")       # 引数を省くと SOUNDCRAFT_API_URL と SOUNDCRAFT_API_TOKEN を読む
api.status()
api.get_geq("aux1")
api.set_geq("aux1", gains_db=[0.0] * 31)    # 31 バンドを一度に設定する
api.set_geq_band("master", band=12, gain_db=-3.0)
api.set_mute(("input", 7), True)
api.wait_fades(timeout=60)                  # 実行中のフェードがなくなるまで待つ
```

API のエラーは例外（`ConfirmRequired` `InvalidArgument` `MixerNotReady` など）に変換する。

### 3.5 テスト

- core: 現在の MCP のテストを移す。
- server: mock のミキサーを起動し、HTTP 経由で最初から最後まで確認する。
- client: サーバーとクライアントをつないで、メソッドとエンドポイントの対応を確認する。

## 4. soundcraft-ui-mcp の変更

- core にあたるコードと mock の submodule を削除し、`soundcraft-api/` を submodule として追加する。
- 各ツールの中身を、`AsyncClient` のメソッド 1 回の呼び出しに置き換える。ツールの名前、引数、戻り値は変えない。
- API のエラーは、現在と同じ文言のエラーに戻してから返す。
- API の接続先は `SOUNDCRAFT_API_URL` と `SOUNDCRAFT_API_TOKEN` で指定する。MCP 自身の HTTP の設定（`MCP_HTTP_*` と `MCP_AUTH_TOKEN`）は残す。
- README に「先に soundcraft-api を起動する」手順を書く。
- テストでは API クライアントをモックに置き換える。

## 5. utone-tuner

### 5.1 処理の流れ

tuner は、出力 1 系統ごとに次の処理を行う。

1. **準備**
   - 変更する前の状態をスナップショットとして保存する。
   - 対象の出力（例: AUX 1/2）以外の出力をミュートする。
   - 測定信号の入力（CH 7/8）を、対象のバスにだけ送る。
   - 測定信号の経路にある処理を外す。
     - CH 7/8 の EQ とダイナミクスをバイパスする。
     - 対象が AUX の場合は、AUX のダイナミクスもバイパスする。
     - 対象の GEQ をフラットに戻す（`POST /v1/geq/{target}/reset` に `confirm=true` を付ける）。

   GEQ はバイパスせず、フラットに戻す。バイパスしたまま補正値を書き込み、あとでバイパスを解除すると、ブーストが一瞬で反映されてしまう。これでは、ブーストをゆっくり上げる安全機構が働かない。
2. **暗騒音の測定**: 何も再生せずに録音し、測定環境の騒音レベルを求める。
3. **音量の調整**
   - PC から出す信号の振幅を、-40 dBFS から少しずつ上げる。
   - マイク入力のピークが目標の範囲（既定は -20〜-12 dBFS）に入り、SN 比が目標（既定は 30 dB）を超えたら止める。
   - 調整中は Ui12 のメーター（`/v1/meters`）を監視し、クリップしそうなら中止する。
   - ミキサーのフェーダーは動かさない。フェーダーは事前にオペレーターが設定しておく。
4. **測定**
   - log sine sweep（既定は 20 Hz〜20 kHz、5 秒、48 kHz）を再生しながら録音する。
   - 録音に逆フィルターを畳み込み、インパルス応答を求める。
   - インパルス応答に窓をかけて周波数特性に変換し、1/6 オクターブで平滑化する。
   - マイクの位置を変えて N 回測り、パワー平均を取る（既定は N=1、推奨は 3〜5）。
5. **最適化**: 測定した特性と目標カーブの差から、31 バンドのゲインを求める（§5.3）。
6. **反映**: `PUT /v1/geq/{target}` でゲインを一度に書き込み、`wait_fades` でブーストのランプが終わるのを待つ。カットはすぐに反映し、ブーストは 1 dB/s で上がる。
7. **検証**
   - もう一度測定し、目標との残差の RMS を求める。
   - 残差が閾値を下回るまで 5〜7 を繰り返す（既定は最大 3 回）。
   - 2 回目以降は、現在のゲインに残差を加えて最適化し直す（閉ループ）。
8. **後片付け**
   - ミュート、送り、バイパスを、スナップショットの状態に戻す。GEQ は補正後の値のまま残す。
   - 処理が正常に終わらなかった場合は、GEQ もスナップショットの値に戻す。Ctrl-C や例外で中断した場合も同じ。
   - 結果をファイルに保存する。

### 5.2 測定

- **オーディオ入出力**
  - tuner はオーディオ入出力を `AudioIO` というインターフェースを通して使う。
  - 標準の実装は `SoundDeviceIO` で、sounddevice（PortAudio）の `playrec` を使う。
  - デバイスは名前の一部で指定する（例: `"Volt 2"`）。デバイス番号は OS や接続順で変わるため。
  - 同じコードが Windows、macOS、Linux で動く。Windows では、これまでどおり UAD Connect から Volt 2 のドライバーをインストールする。
  - 将来、k8s の Pod から ALSA デバイスを使う場合も、`AudioIO` の実装を差し替えるだけで済む（§7）。
- **チャンネル**
  - 出力: Volt 2 の L と R に同じ信号を出す。この信号は Ui12 の CH 7/8 に入る。
  - 入力 1: 測定マイク。
  - 入力 2: GEQ の形状を測るときのループバック（§5.4）。
- **遅延**: tuner は振幅特性だけを使うので、ループバックで遅延を補正する必要はない。窓の位置は、インパルス応答のピークを検出して決める。
- **レベルの基準**
  - 絶対音圧はキャリブレーションしない。
  - 測定した特性は、通過帯域の平均レベルで正規化する。通過帯域はフルレンジで 200 Hz〜2 kHz、サブウーファーで 40〜100 Hz とする。
  - 目標カーブも相対値で定義する。

### 5.3 GEQ の最適化

- **目標カーブ**
  - 使用帯域の中でフラットにする。house curve のような傾きは付けない。
  - REW の設定にならい、2 種類のカーブを用意する。
    - `full_range`: LF Cutoff より下を LF Slope（12 または 24 dB/oct）で落とし、それより上はフラットにする。
    - `subwoofer`: 使用帯域の中をフラットにし、それより上は LPF の特性で落とす。
- **バンドの応答モデル**
  - バンド i のゲインを 1 dB 上げたときの周波数特性の変化を `B_i(f)` と書く。
  - 直列につないだフィルターの特性は dB の和になる。そこで GEQ 全体の特性を `Σ g_i · B_i(f)` で近似する。
  - GEQ がゲインによって Q の変わる型（proportional Q）の場合は、この近似に誤差が出る。この誤差は §5.1 の閉ループで吸収する。
- **目的関数**

  ```
  min  Σ_f w(f) · (M(f) + Σ_i g_i · B_i(f) − T(f))²  +  λ · Σ_i (g_i − g_{i+1})²
  ```

  - `M` は測定した特性、`T` は目標カーブ。
  - `w(f)` は周波数ごとの重み。スピーカーの使用帯域の外（LF Cutoff より下など）では 0 にする。
  - λ は平滑化の重み。隣り合うバンドのゲインが大きく違わないようにする。
- **制約**
  - カットは -15 dB まで。
  - ブーストは既定で +3 dB まで。API の上限（+6 dB）より低く抑える。+6 dB を超えるには `confirm` が必要になる。
  - 使用帯域の外にあるバンドは 0 dB に固定する。
- **ディップの扱い**: 目標より深く落ちた狭い谷は、部屋の干渉で生じることが多く、ブーストしても埋まらない。tuner はこうした帯域の重みを下げ、無理に持ち上げない。
- **ソルバー**: 有界の線形最小二乗問題として、`scipy.optimize.lsq_linear` で解く。平滑化の項は、行列に行を追加して表す。

### 5.4 GEQ の形状の実測（最初の 1 回だけ）

Ui12 の GEQ の Q とフィルターの型は公開されていない。tuner は、まず「1/3 オクターブ間隔、Q≈4.3 の constant-Q ピーキングフィルター」を仮定して `B_i(f)` を作る。その後、次の手順で実機の値に置き換える。

1. Ui12 の出力（例: AUX 4）を、ケーブルで Volt 2 の入力 2 につなぐ。
2. GEQ をフラットにして測定し、基準の特性とする。
3. バンドを 1 つずつ +6 dB と -6 dB に設定して測定し、基準との差を取る。
4. 結果を `geq_model.json` に保存する。以後の最適化ではこのファイルを使う。

この手順は `utone-tuner calibrate-geq` コマンドで実行する。

### 5.5 会場プロファイル

出力と目標カーブの対応は、TOML ファイルで定義する。

```toml
[api]
url = "http://127.0.0.1:8180"

[audio]
device = "Volt 2"
samplerate = 48000
mic_input = 1
loopback_input = 2

[signal]
inputs = [["input", 7], ["input", 8]]   # Volt 2 の Monitor Out をつないだ入力

[[outputs]]
name = "スピーカー①"
geq = "master"
target = "full_range"
lf_cutoff_hz = 80
lf_slope_db_per_oct = 24

[[outputs]]
name = "スピーカー②"
geq = "aux1"            # AUX 1/2 はステレオリンクしている
target = "full_range"
lf_cutoff_hz = 80
lf_slope_db_per_oct = 24

[[outputs]]
name = "ウーファー"
geq = "aux3"
target = "subwoofer"
```

### 5.6 CLI

```bash
utone-tuner devices                           # オーディオデバイスを一覧する
utone-tuner check                             # API への接続、デバイス、配線（測定信号がマイクに届くか）を確認する
utone-tuner measure --output スピーカー②      # 測定だけを行う（GEQ は変えない）
utone-tuner tune --output スピーカー② --positions 3
utone-tuner apply results/<run>/gains.json    # 保存した補正値を反映する
utone-tuner calibrate-geq                     # GEQ の形状を実測する（§5.4）
```

複数の位置で測るときは、1 か所測るたびに、マイクを動かすよう端末に表示する。担当者が Enter を押すと、次の測定に進む。

Web UI は v1 では作らない。ただし処理の本体を CLI から分けておくので、後から追加できる。

### 5.7 出力ファイル

tuner は結果を `results/<YYYYMMDD-HHMMSS>-<output>/` に保存する。

| ファイル | 内容 |
| --- | --- |
| `config.toml` | 実行時の設定のコピー |
| `measurements/*.npz` | 録音、インパルス応答、周波数特性 |
| `before.txt` / `after.txt` | 補正前と補正後の周波数特性。REW にインポートできる形式（周波数、SPL、位相）で書き、REW でも比較できるようにする |
| `gains.json` | 反映した 31 バンドのゲイン、反映前のゲイン、残差の RMS |
| `report.png` | 補正前、補正後、目標カーブを重ねたグラフと、GEQ のゲイン |

### 5.8 モジュール構成

```
utone-tuner/
├ soundcraft-api/           submodule
├ src/utone_tuner/
│ ├ audio.py                AudioIO と SoundDeviceIO
│ ├ signals.py              log sweep、逆フィルター、ピンクノイズ
│ ├ measure.py              インパルス応答、窓、平滑化、平均
│ ├ target.py               目標カーブ
│ ├ geq_model.py            B_i(f) の生成、読み込み、実測
│ ├ optimize.py             lsq_linear による最適化
│ ├ session.py              §5.1 の流れ（スナップショットと復元を含む）
│ ├ mixer.py                ルーティング、ミュート、GEQ の操作（soundcraft-api クライアントを使う）
│ ├ report.py               結果の保存、REW 形式の出力、グラフ
│ ├ config.py               会場プロファイルの読み込み
│ └ cli.py
└ tests/
```

### 5.9 テスト

- `signals` と `measure`: 既知のフィルターに通した合成信号を使う。オーディオデバイスなしで、元の特性を復元できるか確かめる。
- `optimize`: 既知の誤差カーブを与え、制約を守ったまま残差が減るか確かめる。
- `session`: `AudioIO` を、仮想の部屋（フィルター）を通す偽の実装に置き換える。これを mock のミキサーと soundcraft-api に組み合わせ、閉ループ全体を確かめる。

## 6. OS への対応

- 3 つのリポジトリは、どれも純粋な Python（3.12 以上）と uv で動かす。OS に依存する処理は `AudioIO` の中に閉じ込める。
- ファイルのパスは `pathlib` で扱う。結果の保存先は設定で変えられるようにする。
- CI では、Windows、macOS、Linux の 3 つの環境でテストを実行する（GitHub Actions のマトリクス）。

## 7. 将来 k8s に載せるための準備

v1 では k8s に対応しない。ただし、次の点を守り、後から対応できるようにしておく。

- すべての設定を環境変数で与えられるようにする。待ち受けアドレスも変えられるようにする（コンテナでは `0.0.0.0` で待ち受ける）。
- `/healthz` を用意する。readiness probe と liveness probe に使える。
- soundcraft-api は 1 つのプロセスで状態を持つ前提で作る（k8s では `replicas: 1`、Recreate にする）。
- SIGTERM を受けたら、フェードを止め、ミキサーとの接続を閉じてから終了する。
- tuner の処理の本体は CLI から分けておく。Web UI や常駐プロセスにしやすくするため。
- オーディオ入出力は `AudioIO` で差し替えられるようにしておく。Pod に `/dev/snd` をマウントし、ALSA のデバイスを名前で指定すれば、Pod からも Volt 2 を使える。dmxctl のデバイスのマウントと同じ方法である。

将来の配置は次のように想定している。soundcraft-api の Pod は VXLAN で VLAN 40（`pa`）につなぎ、ミキサーと通信する。マニフェストは `k8s/manifest/soundcraft-api/` に、Application は `k8s/manifest/apps/soundcraft-api.yaml` に置く。

## 8. 作業の順序

1. `TechnoTUT/soundcraft-api` を作る。`soundcraft-ui-mcp` から core、テスト、mock の submodule を移す。履歴は新しく始め、最初のコミットメッセージは `init` とする。
2. soundcraft-api のサーバー、クライアント、テストを実装する。テストには mock のミキサーを使う。
3. `soundcraft-ui-mcp` を API クライアントを使う形に書き換える。ツールの外から見た挙動は変えない。
4. utone-tuner の骨組みを作る。`signals`、`measure`、`optimize` を、合成信号を使って実装し、テストする。
5. 偽の `AudioIO` と mock のミキサーを使い、`session` の閉ループを最後まで動かす。
6. 実機で次の順に試す: 配線の確認、GEQ の形状の実測（§5.4）、1 系統の補正。補正の結果を REW の結果と比べる。

## 9. 決定事項と未決事項

### 決定事項

| 項目 | 決定 |
| --- | --- |
| soundcraft-api の履歴 | 新しい履歴で始める。最初のコミットメッセージは `init` |
| CH 7/8 のルーティング | tuner が自動で設定し、終わったら元に戻す。フラットにする作業の全体を自動化する方針のため |
| 目標カーブ | 使用帯域の中でフラットにする |

### 未決事項

1. **MCP からの API の自動起動**: MCP を起動したときに soundcraft-api も起動するか。案では起動せず、先に API を起動する運用にする。
2. **tuner からの API の自動起動**: tuner がローカルで soundcraft-api を起動するか（`--spawn-api`）。案では起動しない。
3. **ブーストの上限**: 既定の +3 dB でよいか。
4. **GEQ の形状を測るケーブル**: ループバック用のケーブル（Ui12 の出力から Volt 2 の入力 2 へ）を用意できるか。
