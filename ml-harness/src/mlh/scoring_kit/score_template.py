"""<何を採点するかを1文で書く>。"""

from mlh_scoring import Invalid, Score, ScoringInputs, run


def score(inputs: ScoringInputs) -> Score | Invalid:
    """Runの出力を採点する。

    inputs.artifacts_dir のファイルは信用せず、形と範囲を確かめる。条件に反する出力は、
    例外ではなく Invalid で返す。理由に、正解の内容がわかる文を書かない。
    """
    # 1. inputs.labels_dir から、評価用の正解を読む。
    # 2. inputs.artifacts_dir から、Runの出力を読み、形と範囲を確かめる。
    # 3. 指標を計算して返す。
    return Invalid(reason="採点の処理を、まだ書いていません")


if __name__ == "__main__":
    run(score)

