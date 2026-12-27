"""Read evidence measurements without converting between different units or scales."""

from dataclasses import dataclass
from decimal import Decimal
import re


@dataclass(frozen=True)
class Measurement:
    value: Decimal
    negative: bool = False
    unit: str = ''
    scale: int | None = None
    per_unit: bool = False

    @property
    def signed_value(self):
        return self.value, self.negative

    def matches_record(self, claim):
        """Old review records may omit a unit or scale, which source matching still checks."""
        return (
            self.signed_value == claim.signed_value
            and (not self.unit or self.unit == claim.unit)
            and (self.scale is None or self.scale == claim.scale)
            and (not self.per_unit or claim.per_unit)
        )


_UNIT_ALIASES = {
    '%': '%|percent|퍼센트',
    '%p': '%p|% p|%포인트|% 포인트|percentage point|percentage points|퍼센트포인트|퍼센트 포인트',
    'bps': 'bp|bps|basis point|basis points',
    'ms': 'ms|msec|millisecond|milliseconds|밀리초',
    's': 's|sec|secs|second|seconds|초',
    'min': 'min|mins|minute|minutes|분',
    'h': 'h|hr|hrs|hour|hours|시간',
    'day': 'd|day|days|일|일간',
    'week': 'week|weeks|주|주간',
    'week-index': '주차',
    'month': 'month|months|월|개월',
    'year': 'year|years|년',
    'kg': 'kg|kilogram|kilograms|킬로그램',
    'g': 'g|gram|grams|그램',
    'mg': 'mg|milligram|milligrams|밀리그램',
    'km': 'km|kilometer|kilometers|킬로미터',
    'm': 'm|meter|meters|미터',
    'cm': 'cm|centimeter|centimeters|센티미터',
    'mm': 'mm|millimeter|millimeters|밀리미터',
    'KB': 'KB|kilobyte|kilobytes|킬로바이트',
    'MB': 'MB|megabyte|megabytes|메가바이트',
    'GB': 'GB|gigabyte|gigabytes|기가바이트',
    'KRW': 'krw|원|₩|won',
    'USD': 'usd|$|달러|dollar|dollars',
    'EUR': 'eur|€|유로|euro|euros',
    'GBP': 'gbp|£|파운드',
    'JPY': 'jpy|¥|엔',
    'fold': '배|times',
    **{counter: counter for counter in '건 개 명 회 곳 편 종 대 행 점 번'.split()},
}
_UNIT_CODES = {alias.casefold(): unit for unit, names in _UNIT_ALIASES.items() for alias in names.split('|')}
_SCALE_VALUES = {
    '백': 100,
    '천': 1_000,
    '만': 10_000,
    '십만': 100_000,
    '백만': 1_000_000,
    '천만': 10_000_000,
    '억': 100_000_000,
    '십억': 1_000_000_000,
    '백억': 10_000_000_000,
    '천억': 100_000_000_000,
    '조': 1_000_000_000_000,
    'thousand': 1_000,
    'million': 1_000_000,
    'billion': 1_000_000_000,
    'trillion': 1_000_000_000_000,
}
_SHORT_CURRENCY_SCALE = {'k': 1_000, 'm': 1_000_000, 'b': 1_000_000_000, 't': 1_000_000_000_000}
_TRANSLATION = str.maketrans({
    **dict(zip('０１２３４５６７８９＋－−％．，', '0123456789+--%.,', strict=True)),
    '\u00a0': ' ', '\u2007': ' ', '\u2009': ' ', '\u202f': ' ', '\u3000': ' ',
})


def _alternatives(phrases):
    return '|'.join(
        re.escape(phrase).replace(r'\ ', r'[ \t]+')
        for phrase in sorted(phrases, key=lambda phrase: (-len(phrase), phrase))
    )


# Consume identifier digits before identifying measurements, as in P95-3%.
_ATOM = re.compile(
    r'(?P<number>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)'
    r'|[A-Za-z_][A-Za-z_0-9]*'
)
_SCALAR = re.compile(r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+')
_SIGNS = '+-±∓–‒'
_CURRENCY_SYMBOLS = '₩$€£¥'
_CURRENCY_CODES = {'KRW', 'USD', 'EUR', 'GBP', 'JPY'}
_UNIT = re.compile(rf'(?:{_alternatives(_UNIT_CODES)})(?![A-Za-z])', re.IGNORECASE)
_SCALE = re.compile(rf'(?:{_alternatives(_SCALE_VALUES)})(?![A-Za-z])', re.IGNORECASE)
_SHORT_SCALE = re.compile(r'[kmbt](?![A-Za-z])', re.IGNORECASE)
_SUFFIX_WORD = re.compile(r'[A-Za-zµμ°]+|[가-힣]+|[%％°±∓²³^]')
_COMPOUND_UNIT = re.compile(
    rf'(?:/[ \t]*(?=[A-Za-z가-힣0-9µμ])|\bper\b|\^[ \t]*[+-]?[0-9]'
    rf'|[·⋅*×][ \t]*(?:{_alternatives(_UNIT_CODES)})(?![A-Za-z가-힣]))',
    re.IGNORECASE,
)
_AMBIGUOUS_RANGE = re.compile(r'[ \t]*[-–‒][ \t]*(?=[0-9]|\.[0-9])')
_HORIZONTAL_SPACE = re.compile(r'[ \t]*')
_HANGUL_WORD = re.compile(r'[가-힣]+')
_PER_UNIT = re.compile(r'당')
_KOREAN_TAIL = re.compile(
    r'(?:(?:이었|였|이)(?:다(?:고|는|면)?|며|으며|고|는데|지만|라(?:고|는|서)?|므로|던|음)'
    r'|(?:으로|로|에서)(?:는|도|만)?|으로부터|에게|부터|까지|보다'
    r'|은|는|이|가|을|를|의|에|와|과|도|만|여|가량|정도|인|다|고|며|지만|라고|라는)'
)
_NONUNIT_ENGLISH = frozenset(
    'after and are as at before by compared during for from had has in is of on or than that then to '
    'versus vs was were while with without'.split()
)


def _match_suffix(pattern, text, position):
    return pattern.match(text, _HORIZONTAL_SPACE.match(text, position).end())


def _following_unit(text, position):
    match = _match_suffix(_UNIT, text, position)
    if match and re.search('[가-힣]$', match.group()):
        tail = _HANGUL_WORD.match(text, match.end())
        if tail and tail.group() != '당' and not _KOREAN_TAIL.fullmatch(tail.group()):
            # 대 in 대비 is prose, not a count suffix.
            return None
    return match


def _key(text):
    return ' '.join(text.casefold().split())


def _skip_left_space(text, position):
    while position and text[position - 1] in ' \t':
        position -= 1
    return position


def _leading_parts(text, position):
    """Read a sign and currency prefix without absorbing text from an earlier line."""
    cursor = _skip_left_space(text, position)
    start, currency, sign, duplicate_sign = position, '', '', False
    if cursor and text[cursor - 1] in _SIGNS:
        sign = text[cursor - 1]
        start = cursor - 1
        cursor = _skip_left_space(text, start)

    if cursor and text[cursor - 1] in _CURRENCY_SYMBOLS:
        currency = _UNIT_CODES[text[cursor - 1]]
        start = cursor - 1
    elif cursor >= 3 and (sign or cursor < position):
        # Currency codes must be separate from a preceding ASCII identifier.
        code = text[cursor - 3:cursor].upper()
        previous = text[cursor - 4:cursor - 3] if cursor > 3 else ''
        if code in _CURRENCY_CODES and not re.fullmatch(r'[A-Za-z0-9_]', previous):
            currency = code
            start = cursor - 3

    if currency:
        cursor = _skip_left_space(text, start)
        if cursor and text[cursor - 1] in _SIGNS:
            duplicate_sign = bool(sign)
            sign = text[cursor - 1]
            start = cursor - 1
    return start, currency, sign, duplicate_sign


def _number_parts(text, atom, previous_end):
    start, currency, sign, duplicate_sign = _leading_parts(text, atom.start())
    position = atom.end()
    scale_match = _match_suffix(_SCALE, text, position)
    if not scale_match:
        short = _match_suffix(_SHORT_SCALE, text, position)
        if short and (currency or (short.start() == position and short.group() == 'k')):
            scale_match = short
    scale = None
    if scale_match:
        key = _key(scale_match.group())
        scale = _SCALE_VALUES.get(key) or _SHORT_CURRENCY_SCALE[key]
        position = scale_match.end()

    unit_match = _following_unit(text, position)
    unit = _UNIT_CODES[_key(unit_match.group())] if unit_match else ''
    end = unit_match.end() if unit_match else position
    per = _PER_UNIT.match(text, end) if unit else None
    if per:
        end = per.end()
    word = _match_suffix(_SUFFIX_WORD, text, end)
    error = ''
    if sign in {'±', '∓', '–', '‒'} or duplicate_sign:
        error = '수치 부호가 모호합니다. 원문에서 부호와 범위를 확인하세요.'
    elif _AMBIGUOUS_RANGE.match(text, end) or (
        sign == '-' and previous_end is not None and not text[previous_end:start].strip()
    ):
        error = '붙어 있는 하이픈이 범위인지 부호인지 확인하세요.'
    elif currency and unit and currency != unit:
        error = '수치의 통화 표기가 일치하지 않습니다.'
    elif _match_suffix(_COMPOUND_UNIT, text, end):
        error = '복합 단위는 자동 비교할 수 없습니다. 원문과 초안의 단위를 직접 확인하세요.'
    elif word:
        tail = word.group()
        korean_ok = _KOREAN_TAIL.fullmatch(tail)
        if (word.start() == end and not korean_ok) or (
            not unit and not korean_ok and not re.search('[가-힣]', tail) and tail.casefold() not in _NONUNIT_ENGLISH
        ):
            error = '지원하지 않는 수치 단위입니다. 원문과 초안의 단위를 직접 확인하세요.'
    number = Measurement(Decimal(atom['number'].replace(',', '')), sign == '-', unit or currency, scale, per is not None)
    return start, end, number, error


def scan_measurements(text, start=0, end=None):
    """Keep original source offsets. Unsupported forms in the evidence span raise ValueError."""
    normalized = text.translate(_TRANSLATION)
    end = len(text) if end is None else end
    found = []
    previous_end = None
    for atom in _ATOM.finditer(normalized):
        if atom.start() >= end:
            break
        if atom['number'] is None or (previous_end is not None and atom.start() < previous_end):
            continue
        left, right, number, error = _number_parts(normalized, atom, previous_end)
        previous_end = right
        if start <= left and right <= end:
            if error:
                raise ValueError(error)
            found.append(number)
    return found


def parse_review_measurements(values):
    if not isinstance(values, list) or not values:
        raise ValueError('근거에 연결할 부호와 수치를 명시하세요.')
    numbers = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError('근거에 연결할 부호와 수치를 명시하세요.')
        text = value.strip().translate(_TRANSLATION)
        atom = next((match for match in _ATOM.finditer(text) if match['number'] is not None), None)
        if atom is None:
            raise ValueError('근거에 연결할 부호와 수치를 명시하세요.')
        left, right, number, error = _number_parts(text, atom, None)
        if error or left != 0 or right != len(text):
            raise ValueError('근거에 연결할 부호와 수치를 명시하세요.')
        numbers.append(number)
    return numbers
