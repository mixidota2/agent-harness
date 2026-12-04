# Domain modeling

業務ルール、状態、許可・禁止される操作が主要な設計判断に含まれる場合だけ適用する。

## 最初に確認するもの

- 現場で使われる用語とcontext
- entityを識別するkeyとlifecycle
- 値の妥当性と単位
- 状態遷移と禁止遷移
- 操作前後で必ず成立する不変条件
- 誰が状態変更を決定できるか
- 正として保存されるsource

## Ownerを区別する

- `semantic owner`: 値や状態の意味を定義する場所
- `invariant owner`: 不正状態を防ぐ場所
- `state authority`: 状態変更を決定できる場所
- `source of truth`: 正として保存されるsystemまたはdata
- `writer`: 実際に書き込む経路
- `reader`: 読み取る経路

これらを同一と仮定しない。ただし、理由なく複数moduleへ分散させない。

## Modelを作る判断

- identityとlifecycleが重要ならentityを検討する。
- 単位、検証、比較規則を持つ値ならvalue objectを検討する。
- 値の集合に意味がなく単なるtransportならdataclassやmappingで十分な場合がある。
- `NewType`はstaticな取り違え防止には使えるが、runtime validationやbehaviorは提供しない。
- primitiveをclass化すること自体を目的にしない。

状態変更は意味あるoperationへ閉じ込める。

```python
order.cancel(now=clock.now())
```

各所から次のように直接変更させない。

```python
order.status = OrderStatus.CANCELLED
```

## Alternate writerを探す

通常のapplication codeだけでなく、次を確認する。

- ORM hook、bulk update、raw SQL
- serializer/deserializer
- fixture、factory、seed
- admin画面、maintenance script、migration
- scheduled job、event consumer、retry処理
- cache復元、snapshot import

不正状態を作れる経路が残るなら、directory構造だけを整えても完了ではない。

## Failure後の状態

外部side effectを伴うoperationでは、成功・失敗だけでなくtimeout、部分成功、結果不明、重複実行後の状態を定義する。domainがvendor例外を直接知る必要があるかは`interface-boundaries.md`で判断する。

## 状態表現・操作コマンド・実行可能領域の設計規律

- **派生フラグの二重保持を禁止する**：`is_confirmed` と `has_unconfirmed_changes` のように論理的に従属する複数の boolean を別々に保持・更新すると、楽観更新や部分更新で矛盾が生じる。単一の状態区分（Enum / Literal）または単一の導出プロパティに統一する。
- **構造化キーを使う（プレフィックス埋め込み文字列の禁止）**：`"division:D01"` のように1つの文字列 ID に種別プレフィックスを埋め込んで各所で `startswith` / `removeprefix` パースする設計を避け、`scope_kind` と `scope_code` の構造化フィールドで表現する。
- **評価値計算と実行可能領域（Feasibility Domain）のオーナーを分離する**：予測・スコアリング等の計算モジュールは「与えられた候補に対する評価値の算出」に専念させ、「0を選択肢に含めるか」「どの下限を緩和するか」といった業務制約・実行可能領域の判断を混ぜない。制約構築とソルバー入力契約の1か所で実行可能領域を決め、最適化時の目的関数と保存後の事後評価が境界条件（数量 0［除外・不採用］等）で矛盾しないようにする。

