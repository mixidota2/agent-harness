"""mlhが原因付きで報告する失敗。"""


class MlhError(Exception):
    """CLIがメッセージをそのまま表示して終了する失敗。"""


class NotFoundError(MlhError):
    """指定されたIDがRegistryまたは保存先に存在しない。"""


class ConflictError(MlhError):
    """既存の記録と矛盾する登録・状態変更を拒否した。"""

