"""对客户端读取的成员课表版本做校验。写入方先锁定 shared_plans 行。"""


class ScheduleVersionError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def parse_version(value, *, text: bool = False) -> int:
    if value is None:
        raise ScheduleVersionError("缺少课表版本，请刷新课表后再保存。", 428)
    if text and isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 16:
        value = int(value)
    if type(value) is not int or not 1 <= value <= 9007199254740991:
        raise ScheduleVersionError("expected_version 必须为正的安全整数。", 400)
    return value


def check_version(current: int | None, expected: int | None) -> None:
    if current is not None and expected is None:
        raise ScheduleVersionError("覆盖已有课表需要版本号，请先读取最新课表。", 428)
    if current != expected:
        raise ScheduleVersionError("课表已在其他窗口更新，本次未保存。请刷新后核对再操作。", 409)
