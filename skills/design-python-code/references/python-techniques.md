# Pythonでの実現方法

設計判断をPythonへ表現するときに使う。ここにある機能を採用すること自体を目的にしない。

## Dataとdomain

- `@dataclass(frozen=True)`: immutableな値や明示的なinput/resultに使う。validationが必要なら`__post_init__`またはfactoryを検討する。
- `Enum`: 許可された有限状態を表す。状態遷移ruleはEnumへ詰め込む必要はない。
- `NewType`: static type checkerによるID等の取り違え防止に使う。runtimeでは元の型である点を明記する。
- plain function: 状態を持たないoperationやdependencyを明示的に引数で渡せる処理では、classより先に検討する。

## Structural typing

consumerが必要とする小さな契約には`typing.Protocol`を使える。

```python
class Clock(Protocol):
    def now(self) -> datetime: ...
```

runtime checkが必要でなければ`@runtime_checkable`を付けない。Protocolにprovider固有methodを増やさない。

## Package facade

```python
# forecasting/__init__.py
from .evaluation import evaluate_leave_one_out

__all__ = ["evaluate_leave_one_out"]
```

facadeは安定させたい公開面がある場合に使う。application内部の小packageへ一律に作らない。

## Dependency injection

- constructorまたはfunction argumentを既定にする。
- object graphはentrypoint近くのcomposition rootで組み立てる。
- service locatorやglobal mutable singletonを安易に導入しない。
- frameworkのDI containerを使う場合も、domain/use caseをcontainer APIへ依存させない。

## Import

- projectの既存規約を優先する。
- package間は読み手がownerを追いやすいabsolute importを基本候補にする。
- package内部の明確なprivate relationではrelative importも許容する。
- import cycleは共通moduleへ移す前に、相互依存する意味やstate authorityを再評価する。
- 型注釈のためだけのcycleなら`TYPE_CHECKING`やforward referenceを使えるが、runtime依存のcycleを隠さない。

## Sync/asyncと例外

- sync/async境界はentrypointまたはadapterへ寄せ、domain modelへevent loop事情を漏らさない。
- vendor例外はadapterで意味あるapplication failureへ変換する。
- 捕捉して回復できない例外を抽象化のためだけにwrapしない。

## 表形式データ・標準ライブラリ・既存依存の活用（冗長記述の排除）

手書きループや車輪の再発明でコードが肥大化・難読化するのを防ぐため、書く前に「宣言的な構文または導入済みライブラリで書けないか」を確認する。

### 1. 単純変換の `for` + `append` → 内包表記・ジェネレータ・`map`
`try/except`・`break`/`continue`・多重ネストを含まない平坦な射影・フィルタで空リストへ1件ずつ `append` するだけの処理は、内包表記・ジェネレータ式で平坦に書く（複雑なエラー処理や副作用を伴うループまで無理に内包表記へ押し込まない）。

```python
# NG: 単純変換に状態変数と手続きループを使う
out = []
for row in rows:
    if row.count > 0:
        out.append(row.item_id)

# OK: 意図が1行で読める内包表記にする
out = [row.item_id for row in rows if row.count > 0]
```

### 2. Polars `DataFrame` の `.to_dicts()` ループ降格禁止
Polars `DataFrame` に対する重複排除・集計・結合・窓計算・条件抽出・欠損補完を `.to_dicts()` や `zip(df[col].to_list(), ...)` に落として Python の `for` ループ＋`defaultdict` で手書きしない。列演算で完結させ、ドメイン型への変換は集約済みの最終境界で1回だけ行う。

```python
# NG: 全行を dict 化して Python で集計・重複排除する
max_by_item: dict[str, int] = defaultdict(int)
for rec in df.to_dicts():
    iid = str(rec["item_id"])
    max_by_item[iid] = max(max_by_item[iid], int(rec["count"]))

# OK: Polars のネイティブ集計で完結させる
agg = df.group_by("item_id", maintain_order=True).agg(pl.col("count").max())
max_by_item = dict(agg.iter_rows())
```

### 3. 長大な `if/elif/else` → `match/case` またはディスパッチ表
同一の値・列挙型・構造タグに対する分岐が 4 分岐以上になるとき（独立条件の組み合わせや単純な数値範囲比較は除く）、長い `if/elif/else` チェーンを直書きしない。構造的パターンマッチには `match/case` を使い、10 分岐以上の操作コマンドは型付きハンドラ辞書（`dict[str, Handler]`）＋共通のガード/退却レスポンス生成ヘルパーで重複を排除する。

```python
# OK: 構造・タグ分岐には match/case を使う
match command:
    case SetCount(item_id=iid, count=0):
        return abolish_item(state, iid)
    case SetCount(item_id=iid, count=cnt):
        return update_count(state, iid, cnt)
    case ResetAll():
        return reset_state(state)
```

### 4. アルゴリズム手書き前の「3 段階ライブラリ確認ゲート」
数値計算・グラフ探索・統計回帰・組合せ最適化・パーサ・状態機械・スケジューリング等を **50 行以上手書きする前に**、次の 3 段階で既存ライブラリによる代替を検討する（独自実装してよいのは、業務固有の制約・要件により既存ライブラリでは表現できない部分だけとする）。

1. **標準ライブラリ・導入済みライブラリで書けるか確認する**：
   - 不変データクラスの更新・シリアライズ：全フィールド手書き転記 → `dataclasses.replace`、リクエスト検証・JSON 変換の反復 → Pydantic 共通基底 `BaseModel` / `TypeAdapter`
   - 連続区間・グルーピング：状態変数付きインデックス走査 → `itertools.groupby`
   - 距離行列・連結成分・クラスタリング：二重ループ＋手書き BFS → NumPy ブロードキャスト＋`scipy.sparse.csgraph.connected_components`
   - 線形・整数・組合せ最適化：疎行列インデックスの手書き管理やアドホックな修復ループ → `ortools.linear_solver.pywraplp` / `ortools.sat.python.cp_model` の宣言的制約式
   - ロバスト回帰・前処理：手書き IRLS 反復や文字列 factorize ループ → `scikit-learn`（`HuberRegressor` 等）や Polars `Enum` / `to_physical()`
2. **導入済みで足りなければ、実績・保守性のある外部ライブラリを調べて導入（`uv add`）を検討する**：
   - 広く使われており継続保守されている標準的ライブラリ（例：グラフなら `networkx` / `scipy.sparse.csgraph`、幾何なら `shapely`、スケジュール・制約なら `ortools` 等）が存在し、自前実装より明確に短く安全になるなら導入候補にする。
   - リポジトリの依存制約・ライセンス・バンドルサイズを確認し、数行で済む処理のために巨大依存を入れない。新規 `uv add` は設計時提案または実装前の合意を経る（read-only レビュー時は提案に留める）。
   - Web API の起動時間・メモリ上限に影響する重い依存は、`pyproject.toml` の `optional-dependencies` へ分離して Web 入口から隔離し、`api.main` から import 非到達であることを境界テストで確認する。
3. **既存ライブラリで代替できない業務固有ロジックだけを手書きする**：
   - 手書きを選ぶ場合は、どの要件が既存ライブラリと合わなかったかをコメントまたは設計メモに 1 行残し、境界値テストを併設して完了を観測する。
   - 複数行テーブルから「1エンティティ1行の属性辞書」を作る処理は複数関数へコピペせず、単一ヘルパーで導出して再利用する。

