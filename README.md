# utone-tuner

"The Utopia Tone" の PA チューニングを自動化するツールです。スピーカーを測定し、Soundcraft Ui12 のグラフィック EQ で周波数特性をフラットにします。

測定には測定マイクを使います。ミキサーは [soundcraft-api](https://github.com/TechnoTUT/soundcraft-api) を通して操作します。

設計は [docs/design.md](docs/design.md) を参照してください。

## 目的

現在は「Room EQ Wizard（REW）を用いた音響最適化」に沿って、手作業による 5 つの手順で行われています。

1. 測定しない出力をミュートし、EQ をフラットにする。
2. REW でスピーカーを測定する。
3. REW の「Optimise Gains」で、Ui12 のグラフィック EQ（GEQ）のゲインを計算する。
4. 計算したゲインを Ui12 に手で入力する。
5. もう一度測定して比べる。

utone-tuner は、これらの手順をすべて自動で行います。

フラットな特性は音作りの出発点です。ジャンルやイベントに合わせた音作りは、これまでどおり人がその上に重ねて行います。

## 全体構成

システムは 2 つのリポジトリから構成されます：

| リポジトリ | 役割 |
| --- | --- |
| soundcraft-api | ミキサーを操作する HTTP サーバーと、その Python クライアント |
| utone-tuner（このリポジトリ） | スピーカーを測定し、soundcraft-api を通して GEQ を補正する |

```mermaid
flowchart LR
  mcp[soundcraft-ui-mcp] -->|HTTP| api[soundcraft-api]
  tuner[utone-tuner] -->|HTTP| api
  tuner <-->|USB| volt[Volt 2]
  mic[測定マイク] -->|XLR| volt
  subgraph ui12[Ui12]
    ctrl[制御<br/>WebSocket]
    ch[CH 7/8] --> bus[Master / AUX<br/>GEQ]
  end
  api -->|WebSocket| ctrl
  volt -->|Monitor Out| ch
  bus --> spk[スピーカー]
  spk -.->|音| mic
```

## セットアップ

```bash
git clone --recurse-submodules https://github.com/TechnoTUT/utone-tuner.git
cd utone-tuner
uv sync
```

- Linux では PortAudio を入れてください（`dnf install portaudio` / `apt install libportaudio2`）。Windows と macOS では不要です。
- soundcraft-api が動いていなければ、tuner が自動で起動します。ミキサーのアドレスは `MIXER_IP`（既定は `192.168.12.22`）で指定します。

## 使い方

`venue.example.toml` を `venue.toml` にコピーし、会場に合わせて書き換えます。

```bash
uv run utone-tuner check                              # API、プロファイル、オーディオデバイスを確認する
uv run utone-tuner devices                            # オーディオデバイスを一覧する
uv run utone-tuner tune --output speaker2             # 1 つの出力を補正する
uv run utone-tuner tune --output speaker2 --positions 3   # マイク位置 3 か所の平均で補正する
uv run utone-tuner apply results/<run>/gains.json     # 保存したゲインをもう一度反映する
uv run utone-tuner gui                                # GUI を起動してブラウザで開く
```

GUI では、tune の開始と中止、測定した周波数特性、ミキサーの GEQ をリアルタイムに見られます。使う前に一度、画面をビルドします（Node.js が必要）。

```bash
npm --prefix web ci
npm --prefix web run build
```

GUI はデスクトップアプリとしても開けます。アプリは `uv run utone-tuner gui` を起動して自分のウインドウに表示し、閉じるとミキサーを元に戻してから終了します。

```bash
npm --prefix desktop ci
npm --prefix desktop start
```

リポジトリの場所は `UTONE_TUNER_DIR`（既定は `desktop/` の親）、会場プロファイルは `UTONE_TUNER_PROFILE`（既定は `venue.toml`）で変えられます。

実行のたびに、結果を `results/<日時>-<出力>/` に保存します。

## 開発

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

画面を変えるときは、`uv run utone-tuner gui --no-browser` を動かしたまま `npm --prefix web run dev` を実行すると、変更がすぐに反映されます。

テストは、偽のミキサーにつないだ soundcraft-api と、部屋を模したオーディオで動くので、機材は不要です。
