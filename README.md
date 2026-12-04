# utone-tuner

会場の PA の周波数特性をフラットにする作業を自動化するツールです。

測定マイクで PA スピーカーを測り、Soundcraft Ui12 のグラフィック EQ を補正します。ミキサーは [soundcraft-api](https://github.com/TechnoTUT/soundcraft-api) を通して操作します。

設計は [docs/design.md](docs/design.md) を参照してください。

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
uv run utone-tuner calibrate-geq --output スピーカー①  # GEQ のフィルター形状を測る
```

実行のたびに、結果を `results/<日時>-<出力>/` に保存します。

## 開発

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

テストは、偽のミキサーにつないだ soundcraft-api と、部屋を模したオーディオで動くので、機材はいりません。
