# utone-tuner

会場の PA の周波数特性をフラットにする作業を自動化するツールです。

測定マイクで PA スピーカーを測り、Soundcraft Ui12 のグラフィック EQ を補正します。ミキサーは [soundcraft-api](https://github.com/TechnoTUT/soundcraft-api) を通して操作します。

設計は [docs/design.md](docs/design.md) を参照してください。

## 目的

いまは Notion の手順書「Room EQ Wizard（REW）を用いた音響最適化」に沿って、手作業で次のように進めています。

1. 測定しない出力をミュートし、EQ をフラットにする。
2. REW でスピーカーを測定する。
3. REW の「Optimise Gains」で、Ui12 のグラフィック EQ（GEQ）のゲインを計算する。
4. 計算したゲインを Ui12 に手で入力する。
5. もう一度測定して比べる。

utone-tuner は、これらの手順をすべて自動で行います。

フラットな特性は音作りの出発点です。ジャンルやイベントに合わせた音作りは、これまでどおり人がその上に重ねて行います。

## 全体構成

システムは 3 つのリポジトリでできています。

| リポジトリ | 役割 |
| --- | --- |
| soundcraft-api | ミキサーを操作する HTTP サーバーと、その Python クライアント |
| soundcraft-ui-mcp | MCP サーバー。soundcraft-api を呼ぶだけ |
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

次の 3 つのルールに従います。

- **ミキサーに接続するのは soundcraft-api だけ。** サーバーは実行中のフェードをすべて覚えていて、人が同じつまみを動かしたことに気づけます。2 つのプログラムが同時に接続すると、互いの書き込みを人の操作と取り違えてしまいます。
- **安全機構はサーバーに置く。** サーバーはレベルをゆっくり上げ、上限を超えるレベルは呼び出し側が確認しない限り拒否し、人の操作を優先します。どのクライアントも同じ保護を受けられます。
- **リポジトリどうしは git submodule で参照する。** uv が submodule を path 依存としてインストールします。

Python のプロジェクトは uv で動かします。Windows、macOS、Linux で動きます。

## セットアップ

```bash
git clone --recurse-submodules https://github.com/TechnoTUT/utone-tuner.git
cd utone-tuner
uv sync
```

- Linux では PortAudio を入れてください（`dnf install portaudio` / `apt install libportaudio2`）。Windows と macOS では追加のインストールはいりません。
- 先に soundcraft-api を起動しておきます（起動方法は soundcraft-api の README を参照）。

## 使い方

`venue.example.toml` を `venue.toml` にコピーし、会場に合わせて書き換えます。

```bash
uv run utone-tuner check                              # API、プロファイル、オーディオデバイスを確認する
uv run utone-tuner devices                            # オーディオデバイスを一覧する
uv run utone-tuner tune --output スピーカー②          # 1 つの出力を補正する
uv run utone-tuner tune --output スピーカー② --positions 3   # マイク位置 3 か所の平均で補正する
uv run utone-tuner apply results/<run>/gains.json     # 保存したゲインをもう一度反映する
```

実行のたびに、結果を `results/<日時>-<出力>/` に保存します。

## 開発

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

テストは、偽のミキサーにつないだ soundcraft-api と、部屋を模したオーディオで動くので、機材はいりません。
