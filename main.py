import yaml
import shioaji as sj
import logging
import logging.config
import datetime
import json
import pdb
from pathlib import Path
from tqdm import tqdm

from src.retriever import Retriever
from src.parser import RSI
from src import utils

# 加载日志配置
logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def code_len_4(c: utils.CodeInfo) -> bool:
    return len(c.code) == 4


def main():
    url_twse = "https://www.twse.com.tw/exchangeReport/MI_INDEX?type=ALL&date=20240301&response=json"
    codes = utils.get_stock_codes_from_url(url_twse)

    f = utils.Filter()
    f.register_logic(code_len_4)   
    target_codes = f.filter(codes)
    key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
    with key_path.open("r") as file:
        key = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(
        key["SecondKey"]["api_key"], 
        key["SecondKey"]["secret_key"]
    )

    retriever = Retriever(api)
    d = datetime.date.today()
    rsi = RSI(retriever)
    for c in tqdm(target_codes):
        try:
            rsi.update(c.code, d, 14)
        except Exception as e:
            # logger.error(f"Error occurred while updating RSI for {c.code}: {e}")
            continue
        if rsi.is_underestimated(c.code):
            logger.info(f"{c.name}: {c.code} RSI < 30, potential rebound approaching.")

    api.logout()


if __name__ == "__main__":
    main()
