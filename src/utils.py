import numpy as np
import requests

from typing import List
from datetime import datetime, timedelta
from shioaji.data import Ticks


def get_stock_codes_from_url(url: str) -> List[str]:
    response = requests.get(url)
    datas = response.json()
    ret = [data[0] for data in datas["tables"][8]["data"]]
    return ret


def generate_dates(
    start_date: str, days: int, forward: bool = True
) -> List[str]:
    start = datetime.strptime(start_date, "%Y-%m-%d")
    if forward:
        return [
            (start + timedelta(days=i)).strftime("%Y-%m-%d")
            for i in range(days)
        ]
    return [
        (start - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)
    ]


def get_average(ticks: List[Ticks]) -> int:
    closes = []
    for t in ticks:
        if t.close:
            closes.extend(t.close)
    avg = np.mean(closes)
    return avg
