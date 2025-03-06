import requests

from typing import List
from datetime import datetime, timedelta


def get_stock_codes_from_url(url: str) -> List[str]:
    response = requests.get(url)
    datas = response.json()
    ret = [data[0] for data in datas["tables"][8]["data"]]
    return ret


def generate_dates(start_date: str, days: int) -> List[str]:
    start = datetime.strptime(start_date, "%Y-%m-%d")
    return [
        (start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)
    ]
