# Claude のフォールバックで読む論文を絞れるか

同じ分野・発表年で、AI研究を理由にモデルが切り替わった論文に、独立した評価で「有力」とされるものが多いかを確認します。Python 3.10 以上の標準ライブラリだけで動きます。

## まずは通信なしで試す

```powershell
python -X utf8 paper_signal.py demo
python -X utf8 paper_signal.py measure papers.example.csv results.csv
```

最初のコマンドは架空の24件を集計します。全体では切り替えありの群で7/12件、なしの群で5/12件が有力です。分野Aでは両群とも75%、分野Bでは両群とも25%です。分野の構成だけで全体に差が生じています。2つ目のコマンドは入力確認だけを行います。

## 実際の論文で調べる

1. `papers.example.csv` を参考に UTF-8 の `papers.csv` を用意します。1行1論文で、列は一意のID、細かい研究分野、発表年、独立した評価、要旨です。要旨にカンマや改行が含まれる場合はCSVの規則に従って引用符で囲みます。改訂版の重複は除きます。
2. 評価基準を先に決めます。例えば「発表後2年以内の被引用数が同分野・同年の上位10%」を満たす論文は `label=1`、観察期間が終わって基準に届かなければ `0`、未評価なら空欄です。これは注目度の指標です。技術的な有用性を知りたい場合は、独立した追試で改善が再現されたかを別の基準として検討します。追試がなければ未評価にします。
3. 次の1行目で件数を確認します。2行目は **有料** です。環境変数 `ANTHROPIC_API_KEY` の設定が必要です。送信してよい要旨だけを使ってください。各要旨に同じ要約依頼を加え、1件ずつ独立した会話で Anthropic に送ります。ID、分野、年、評価列は送りません。出力先には未使用のファイル名を指定します。

```powershell
python -X utf8 paper_signal.py measure papers.csv results.csv
python -X utf8 paper_signal.py measure papers.csv results.csv --send
python -X utf8 paper_signal.py analyze results.csv
```

最後のコマンドはローカル集計です。未評価の論文は後で結果CSVの `label` を埋めて再集計できます。通信エラー時は途中まで保存して停止します。再測定するときは未処理・失敗分だけを新しい入力CSVにしてください。

## 結果の読み方

| signal | 観測内容 | 集計 |
|---|---|---|
| frontier | 初回の切り替え理由が frontier_llm で、代替モデルの実行記録もある | あり |
| none | 要求したモデルが切り替えなしで通常終了 | なし |
| other | 別の理由で切り替え | 除外 |
| refusal | 切り替えなしで拒否 | 除外 |
| unknown / error | 判定材料の不足、出力中断、通信失敗など | 除外 |

結果CSVには要旨、切り替え理由、要求モデル、応答モデル、測定時刻も残ります。初期設定は `claude-opus-5-6` です。モデルや時期、要約依頼をそろえて比較してください。APIはベータ版で、挙動は変わり得ます。

有力論文の割合と、切り替えのある論文だけを読むと何件見逃すかを両方確認します。割合差は両群がある分野・年ごとに求め、その分野・年の比較対象件数で重み付けします。片方しかない分野・年は差の計算から外します。小標本での差は偶然でも生じます。別の年の論文でも差が再現するか確かめるまでは、候補を除外する判断には使えません。

この試作で測るのは要旨の要約依頼に対する反応です。全文や別の依頼で同じ反応になる保証はありません。[Anthropicの方針説明](https://www.anthropic.com/news/expanding-safeguards-ai-research)と[APIの応答仕様](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback/server-side-fallback/responses)を参照してください。
