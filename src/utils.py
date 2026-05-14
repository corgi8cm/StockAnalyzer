import numpy as np
import requests
import shioaji as sj
from enum import Enum

from typing import List, Callable
from datetime import datetime, timedelta, date
from shioaji.data import Ticks
from dataclasses import dataclass


@dataclass
class CodeInfo:
    code: str
    name: str


class Filter:
    """A class to filter stock codes based on certain criteria."""

    def __init__(self):
        self.logics: List[Callable[[CodeInfo], bool]] = []

    def register_logic(self, logic: Callable[[CodeInfo], bool]):
        self.logics.append(logic)

    def filter(self, codes: List[CodeInfo]) -> List[CodeInfo]:
        """Filter out codes that are not in the desired categories.
        
        Parameters
        ----------
        codes : List[CodeInfo]
            The list of CodeInfo objects to filter.
        
        Returns
        -------
        List[CodeInfo]
            The filtered list of CodeInfo objects.
        """
        filtered = []
        for logic in self.logics:
            for c in codes:
                if logic(c):
                    filtered.append(c)
        return filtered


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
