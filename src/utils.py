import numpy as np
import requests
import shioaji as sj
from enum import Enum

from typing import List
from datetime import datetime, timedelta, date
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
        CodeInfo(code=data[0], name=data[1])
        for data in datas["tables"][8]["data"]
    ]
    return ret


def get_date_n_workdays_before(start_date: date, n: int) -> date:
    """Calculate the date n workdays before the start_date, skipping weekends.
    
    Parameters
    ----------
    start_date : date
        The starting date.
    n : int
        Number of workdays to go back.
    
    Returns
    -------
    date
        The date n workdays before start_date.
    """
    current = start_date
    while n > 0:
        current -= timedelta(days=1)
        if current.weekday() < 5:  # Monday to Friday
            n -= 1
    return current
