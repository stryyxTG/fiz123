"""Summarize existing verification logs from stdin without exposing account data."""
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone


ZONE = timezone(timedelta(hours=5))
EVENT = ' | Account verification result | '
OBSERVED = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)')


def summarize(lines):
    counts = Counter()
    first_seen = {}
    dates = Counter()
    identities = defaultdict(set)
    for line in lines:
        prefix, sep, payload = line.partition(EVENT)
        if not sep:
            continue
        fields = dict(item.split('=', 1) for item in payload.strip().split(' | ') if '=' in item)
        status = fields.get('freeze')
        if status not in ('unknown', 'active', 'frozen'):
            continue
        counts[status] += 1
        if status != 'frozen':
            continue
        try:
            stamp = int(fields.get('since', ''))
            if stamp <= 0:
                raise ValueError
            frozen = datetime.fromtimestamp(stamp, ZONE)
        except (ValueError, OSError, OverflowError):
            counts['undated'] += 1
            continue
        dates[frozen] += 1
        uid = fields.get('actual_id', '')
        if uid.isdecimal():
            identities[frozen].add(uid)
        match = OBSERVED.search(prefix)
        if match:
            try:
                seen = datetime.fromisoformat(match[0]).astimezone(ZONE)
            except (ValueError, OverflowError):
                continue
            first_seen[frozen] = min(seen, first_seen.get(frozen, seen))

    yield 'Результаты проверок, включая повторы. Время UTC+5.'
    yield (f"Без признаков заморозки {counts['active']}, статус неизвестен {counts['unknown']}, "
           f"заморозка {counts['frozen']} (из них без даты {counts['undated']}).")
    for timestamp in sorted(dates):
        seen = first_seen.get(timestamp)
        observed = seen.strftime('%d.%m.%Y %H:%M:%S') if seen else 'неизвестно'
        n = len(identities[timestamp])
        distinct = f', различных ID в старых записях {n}' if n else ''
        yield (f"Заморозка по Telegram {timestamp:%d.%m.%Y %H:%M:%S}. "
               f"Первое наблюдение во входных данных {observed}. "
               f"Записей {dates[timestamp]}{distinct}.")


if __name__ == '__main__':
    for row in summarize(sys.stdin):
        print(row)
