import numpy as np
import requests
import shioaji as sj
from enum import Enum

from typing import List
from datetime import datetime, timedelta
from shioaji.data import Ticks
from dataclasses import dataclass

@dataclass
class CodeInfo:
    code: str
    name: str

def get_stock_codes_from_url(url: str) -> List[CodeInfo]:
    response = requests.get(url)
    datas = response.json()
    ret = [
        CodeInfo(
            code=data[0], 
            name=data[1]
        ) for data in datas["tables"][8]["data"]
    ]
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

class Rank(Enum):
    # 依價格漲跌幅排序
    ChangePercent = sj.constant.ScannerType.ChangePercentRank
    # 依價格漲跌排序
    ChangePrice = sj.constant.ScannerType.ChangePriceRank
    # 依高低價差排序
    DayRange = sj.constant.ScannerType.DayRangeRank
    # 依成交量排序
    Volume = sj.constant.ScannerType.VolumeRank
    # 依成交金額排序
    Amount = sj.constant.ScannerType.AmountRank


def get_code_rank(api: sj.Shioaji, rank_type: Rank, count: int) -> List[str]:
    """
    Get rank of code ordered by the indicated **rank_type**.

    Parameters
    ----------
    api: sj.Shioaji
        The api
    rank_type: Rank
        The type of rank.
    count: int
        The number of rank. 
    """
    scanners = api.scanners(
        scanner_type=rank_type.value, 
        count=count
    )
    return [s.code for s in scanners]