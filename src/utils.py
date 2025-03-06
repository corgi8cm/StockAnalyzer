import requests

from typing import List

def get_stock_codes_from_url(url: str) -> List[str]:
    response = requests.get(url)
    datas = response.json()
    ret = [data[0] for data in datas["tables"][8]["data"]]
    return ret
    