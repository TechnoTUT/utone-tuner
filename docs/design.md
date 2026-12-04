# PA オートチューン 設計

ステータス: 草案（2026-12-05）

## 1. 目的

会場の周波数特性をフラットにする作業を自動化したい。

いまは Notion の手順書「Room EQ Wizard（REW）を用いた音響最適化」に沿って、手作業で次のように進めている。

1. 測定しない出力をミュートし、EQ をフラットにする。
2. REW でスピーカーを測定する。
3. REW の「Optimise Gains」で、Ui12 のグラフィック EQ（GEQ）のゲインを計算する。
4. 計算したゲインを Ui12 に手で入力する。
5. もう一度測定して比べる。

新しいツール utone-tuner は、これらの手順をすべて自動で行う。

フラットな特性は音作りの出発点である。ジャンルやイベントに合わせた音作りは、これまでどおり人がその上に重ねて行う。

## 2. 全体構成

システムは 3 つのリポジトリでできている。

| リポジトリ | 役割 |
| --- | --- |
| soundcraft-api（新規） | ミキサーを操作する HTTP サーバーと、その Python クライアント |
| soundcraft-ui-mcp | MCP サーバー。soundcraft-api を呼ぶだけ |
| utone-tuner（このリポジトリ） | スピーカーを測定し、soundcraft-api を通して GEQ を補正する |

```
soundcraft-ui-mcp ──┐
                    ├── HTTP ──▶ soundcraft-api ── WebSocket ──▶ Ui12
utone-tuner ────────┘
    │
    └── USB ── Volt 2 ── Monitor Out ──▶ Ui12 CH 7/8 ──▶ Master / AUX ──▶ スピーカー
                 ▲
                 └── XLR ── 測定マイク
```

次の 3 つのルールに従う。

- **ミキサーに接続するのは soundcraft-api だけ。** サーバーは実行中のフェードをすべて覚えていて、人が同じつまみを動かしたことに気づける。2 つのプログラムが同時に接続すると、互いの書き込みを人の操作と取り違えてしまう。
- **安全機構はサーバーに置く。** サーバーはレベルをゆっくり上げ、上限を超えるレベルは呼び出し側が確認しない限り拒否し、人の操作を優先する。どのクライアントも同じ保護を受けられる。
- **リポジトリどうしは git submodule で参照する。** uv が submodule を path 依存としてインストールする。

Python のプロジェクトは uv で動かす。Windows、macOS、Linux で動く。

## 3. soundcraft-api

soundcraft-api は、soundcraft-ui-mcp のミキサー操作のコードを独立したリポジトリに移し、HTTP で使えるようにしたものである。ミキサー操作のコード自体は変えない。

3 つの部分からなる。

- **core**: ミキサーへの接続、状態のミラー、フェード、安全ルール。soundcraft-ui-mcp から移す。
- **server**: FastAPI のアプリ。core の操作を 1 つずつ HTTP のエンドポイントとして公開する。FastAPI は `/docs` に API のページも自動で作るので、部員がブラウザで API を読み、試せる。
- **client**: `Client`（同期）と `AsyncClient`（非同期）。メソッドは同じ。

クライアントが必要とするパッケージは少ない。サーバー用のパッケージは `server` extra で別にインストールするので、MCP と utone-tuner には入らない。

### サーバーの起動

```bash
uv run soundcraft-api                                   # http://127.0.0.1:8180、認証なし
SOUNDCRAFT_API_TOKEN=xxxx uv run soundcraft-api --host 0.0.0.0
```

localhost で待ち受けるときは認証がいらない。それ以外のアドレスで待ち受けるときは、トークンを設定するか、`--no-auth` で認証を明示的に切る必要がある。

### tuner のための新機能

ほとんどのエンドポイントは、既存の MCP ツールに対応する。tuner に必要なため、次の 3 つを新しく加える。

- `PUT /v1/geq/{target}`: GEQ の 31 バンドを 1 回のリクエストで設定する。
- `GET /v1/fades`: 実行中のフェードを一覧する。tuner はこれでブーストが終わるのを待てる。
- `WS /v1/stream`: メーター、RTA、状態の変化、フェードの進み具合を送り続ける。

すべてのエンドポイントは付録 A に載せる。

### クライアントの使い方

```python
from soundcraft_api.client import Client

api = Client()                              # SOUNDCRAFT_API_URL と SOUNDCRAFT_API_TOKEN を読む
api.get_geq("aux1")
api.set_geq("aux1", [0.0] * 31)
api.set_mute(("input", 7), True)
api.wait_fades(timeout=60)
```

サーバーがエラーを返すと、クライアントは `ConfirmRequired` や `MixerNotReady` などの例外を出す。

## 4. soundcraft-ui-mcp の変更

- core のコードと mock の submodule を削除し、soundcraft-api を submodule として加える。
- 各ツールを `AsyncClient` の 1 回の呼び出しにする。ツールの名前、引数、結果は変えない。
- MCP サーバーの接続先の API は、`SOUNDCRAFT_API_URL` と `SOUNDCRAFT_API_TOKEN` で指定する。
- soundcraft-api を先に起動する必要があることを README に書く。

## 5. utone-tuner

### 5.1 tuner がすること

tuner は出力を 1 つずつ補正する（例: AUX 1/2）。出力ごとに次の手順を実行する。

1. **ミキサーを準備する。** 現在の状態を保存する。他の出力をミュートする。テスト信号（CH 7/8）を対象の出力にだけ送る。CH 7/8 と対象のバスの EQ とダイナミクスをバイパスする。対象の GEQ をフラットに戻す。
2. **暗騒音を測る。** 無音を録音する。
3. **テストの音量を決める。** テスト信号を -40 dBFS から上げていき、マイクのレベルが適正な範囲に入り、騒音より十分大きくなったら止める。Ui12 のメーターのどれかがクリップに近づいたら中止する。tuner はフェーダーを動かさない。
4. **測定する。** サインスイープを再生して録音し、周波数特性を求める。マイクを複数の位置に動かした場合は、結果を平均する。
5. **ゲインを計算する。** 特性をいちばんフラットに近づける GEQ の 31 バンドのゲインを求める。
6. **反映する。** ゲインを GEQ に書き込み、ブーストが終わるのを待つ。
7. **確認する。** もう一度測定する。まだ十分にフラットでなければ、5〜7 を最大 3 回まで繰り返す。
8. **後片付けをする。** 手順 1 で保存した状態を、新しい GEQ 以外すべて元に戻す。途中で失敗したり中止したりした場合は、GEQ も元に戻す。

tuner は GEQ をバイパスせず、フラットに戻す。バイパスしたままゲインを書き込むと、バイパスを解除したときにすべてのブーストが一度にかかる。これではサーバーの「ゆっくり上げる」安全ルールが働かない。

### 5.2 測定

- tuner は sounddevice ライブラリを使い、Volt 2 で再生と録音を行う。デバイスは「Volt 2」のように名前で探す。デバイス番号はコンピューターごとに違うからである。
- オーディオの入出力は `AudioIO` というインターフェースを通すので、後から実装を差し替えられる。
- Volt 2 は両方の出力から同じテスト信号を出す。入力 1 は測定マイク。入力 2 は GEQ のフィルター形状を測るときだけ使う（§5.4）。
- テスト信号は 20 Hz〜20 kHz の対数サインスイープ。tuner は録音をインパルス応答に変え、さらに 1/6 オクターブで平滑化した周波数特性に変える。
- マイクにはキャリブレーションファイルがないので、tuner は絶対音圧を測らない。特性のレベルではなく形を比べる。

### 5.3 ゲインの計算

目標は、スピーカーの使用帯域の中でフラットな特性である。

- フルレンジスピーカーでは、低域のカットオフより下は 12 または 24 dB/oct で落ち、それより上はフラット。
- サブウーファーでは、使用帯域の中はフラットで、それより上は落ちる。

tuner は最小二乗法でゲインを求める。補正後の特性と目標の差を、次の制約のもとで最小にする。

- カットは -15 dB まで。
- ブーストは既定で +3 dB まで。サーバーは +6 dB までなら確認なしで許す。
- スピーカーの使用帯域の外にあるバンドは 0 dB のまま。
- 隣り合うバンドのゲインが急に変わらないようにする。
- 狭くて深いディップはブーストしない。たいてい部屋の反射が原因で、ブーストしても埋まらない。

### 5.4 GEQ のフィルター形状の測定

Soundcraft は Ui12 の GEQ のフィルター形状を公開していない。tuner は一般的な仮定（1/3 オクターブ間隔、Q ≈ 4.3）から始める。これを実測値に置き換えるには、`utone-tuner calibrate-geq` を一度実行する。

1. Ui12 の出力を、ケーブルで Volt 2 の入力 2 につなぐ。
2. tuner がバンドを 1 つずつブーストとカットし、その変化を電気的に測る。
3. 結果は `geq_model.json` に保存され、以後はこれを使う。

### 5.5 設定

会場プロファイル（TOML）に、出力とその目標を書く。

```toml
[audio]
device = "Volt 2"

[signal]
inputs = [["input", 7], ["input", 8]]

[[outputs]]
name = "スピーカー①"
geq = "master"
target = "full_range"
lf_cutoff_hz = 80

[[outputs]]
name = "スピーカー②"
geq = "aux1"
target = "full_range"
lf_cutoff_hz = 80

[[outputs]]
name = "ウーファー"
geq = "aux3"
target = "subwoofer"
```

### 5.6 コマンド

```bash
utone-tuner check                          # API、オーディオデバイス、配線を確認する
utone-tuner tune --output スピーカー②       # 1 つの出力を補正する
utone-tuner tune --output スピーカー② --positions 3
utone-tuner apply results/<run>/gains.json # 保存したゲインをもう一度反映する
utone-tuner calibrate-geq                  # §5.4
```

実行のたびに、結果を `results/<日時>-<出力>/` に保存する。中身は、測定データ、反映したゲイン、補正前後のグラフ、REW に読み込める形式の補正前後の特性である。

## 6. 後から Kubernetes で動かすために

まだ Kubernetes には対応しないが、後から対応できる設計にしておく。

- 待ち受けアドレスを含め、すべての設定を環境変数で与えられる。
- サーバーにはヘルスチェック用の `/healthz` がある。
- サーバーは状態を持つ 1 つのプロセスである。Kubernetes ではレプリカ 1 つで動かす。
- SIGTERM を受けると、サーバーはすべてのフェードを止め、ミキサーとの接続を閉じてから終了する。
- tuner の処理はコマンドラインの部分と分けてあるので、後から Web UI 付きのサービスとして動かせる。
- オーディオは `AudioIO` を通す。Pod に `/dev/snd` をマウントすれば、ノードに挿した Volt 2 を使える。dmxctl が USB-DMX をマウントしているのと同じ方法である。

## 7. 作業計画

1. soundcraft-api を作る。履歴は新しく始め、最初のコミットメッセージは「init」とする。
2. サーバー、クライアント、そのテストを、mock のミキサーを相手に作る。
3. soundcraft-ui-mcp をクライアントを使う形に書き換える。
4. tuner の測定とゲイン計算を作り、合成信号でテストする。
5. 偽のオーディオデバイスと mock のミキサーで、補正の流れ全体を動かす。
6. 実機で試し、結果を REW と比べる。

## 8. 決定事項と未決事項

決定事項:

- soundcraft-api は新しい履歴で始める。最初のコミットメッセージは「init」。
- CH 7/8 のルーティングは tuner が自分で設定し、終わったら元に戻す。
- 目標の特性はフラット。

未決事項:

1. MCP サーバーや tuner が soundcraft-api を自動で起動するべきか。案では起動しない（先に API を起動しておく）。
2. ブーストの上限は既定の +3 dB でよいか。
3. §5.4 のためのループバック用ケーブル（Ui12 の出力から Volt 2 の入力 2 へ）を用意できるか。

## 付録 A. HTTP API（v1）

チャンネルは `{type}/{n}` と書く。`type` は `input`、`line`、`player`、`fx`、`sub`、`aux` のいずれかで、`n` は 1 から数える。マスターは `master`。GEQ の対象は `master` または `aux1`〜`aux4`。

| メソッドとパス | 用途 |
| --- | --- |
| `GET /healthz` | サーバーがミキサーに接続しているか |
| `GET /v1/status` | 接続、機種、ファームウェア、フェード |
| `POST /v1/reconnect` | ミキサーに接続し直す |
| `GET /v1/overview` | 全チャンネルの概要 |
| `GET /v1/channels/{type}/{n}` | 1 チャンネルの詳細 |
| `PUT /v1/channels/{type}/{n}/fader` | フェーダーを設定する |
| `PUT /v1/channels/{type}/{n}/mute` | ミュートする・解除する |
| `PUT /v1/channels/{type}/{n}/solo` | ソロ |
| `PUT /v1/channels/{type}/{n}/pan` | パン |
| `GET /v1/aux/{bus}` | AUX のミックス |
| `PUT /v1/aux/{bus}/sends/{type}/{n}` | AUX への送りのレベルを設定する |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/mute` | AUX への送りをミュートする |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/pan` | AUX への送りのパン |
| `PUT /v1/aux/{bus}/sends/{type}/{n}/tap` | AUX への送りの取り出し位置（PRE/POST） |
| `GET /v1/channels/{type}/{n}/eq` | チャンネル EQ |
| `PUT /v1/channels/{type}/{n}/eq/bands/{band}` | チャンネル EQ のバンドを設定する |
| `PUT /v1/channels/{type}/{n}/eq/bypass` | チャンネル EQ をバイパスする |
| `PUT /v1/channels/{type}/{n}/hpf` | ハイパスフィルター |
| `GET /v1/channels/{type}/{n}/dynamics` | コンプレッサーとゲート |
| `PUT /v1/channels/{type}/{n}/dynamics/compressor` | コンプレッサーを設定する |
| `PUT /v1/channels/{type}/{n}/dynamics/gate` | ゲートを設定する |
| `PUT /v1/channels/{type}/{n}/dynamics/bypass` | コンプレッサーまたはゲートをバイパスする |
| `GET /v1/meters` | メーターのレベル |
| `GET /v1/spectrum` | RTA を 31 バンドにまとめた値 |
| `GET /v1/geq/{target}` | GEQ のゲイン |
| `PUT /v1/geq/{target}` | GEQ の 31 バンドをまとめて設定する（新規） |
| `PUT /v1/geq/{target}/bands/{band}` | GEQ の 1 バンドを設定する |
| `POST /v1/geq/{target}/reset` | GEQ をフラットに戻す（`confirm` が必要） |
| `PUT /v1/geq/{target}/bypass` | GEQ をバイパスする |
| `GET /v1/fades` | 実行中と最近のフェード（新規） |
| `DELETE /v1/fades` | すべてのフェードを止める |
| `WS /v1/stream` | メーター、RTA、状態の変化、フェードを送り続ける（新規） |

エラーは `{"error": {"code": ..., "message": ...}}` の形で返る。

| HTTP | code | 意味 |
| --- | --- | --- |
| 400 | `invalid_argument` | パラメーターが正しくない |
| 400 | `invalid_address` | チャンネル、バス、バンドが存在しない |
| 401 | `unauthorized` | トークンがない、または正しくない |
| 409 | `confirm_required` | 安全上限を超えている。意図したものなら `confirm: true` を付けて再実行する |
| 503 | `mixer_not_ready` | サーバーがミキサーに接続していない |
