import yaml
import shioaji as sj
import logging
import logging.config
import datetime
import json
import pdb
from pathlib import Path
# from tqdm import tqdm

from src.retriever import Retriever
from src import utils

# 加载日志配置
logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def main():
    url_twse = "https://www.twse.com.tw/exchangeReport/MI_INDEX?type=ALL&date=20240301&response=json"
    codes = utils.get_stock_codes_from_url(url_twse)

    key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
    with key_path.open("r") as file:
        key = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(
        key["SecondKey"]["api_key"], 
        key["SecondKey"]["secret_key"]
    )

    stock_code = "2330"
    retriever = Retriever(api)
    d = datetime.date.today()
    ma5 = retriever.get_day_ma(stock_code, d, 5)
    # logger.info(f"{stock_code} 5-day MA : {ma5:.2f}")

    api.logout()


if __name__ == "__main__":
    main()
