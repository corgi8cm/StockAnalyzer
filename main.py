import yaml
import shioaji as sj
import time

from shioaji.data import Ticks
from pathlib import Path

from src import utils, retriever


def main():
    url_twse = "https://www.twse.com.tw/exchangeReport/MI_INDEX?type=ALL&date=20240301&response=json"
    data = utils.get_stock_codes_from_url(url_twse)

    config_path = Path(__file__).parent.joinpath("config.yaml")
    with config_path.open("r") as file:
        config = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(config["first_key"], config["secret_key"])

    retri = retriever.DataRetriever(api)

    dates = utils.generate_dates("2025-03-06", 50, False)

    ticks = []
    for d in dates:
        ticks.append(retri.get_last_count("2330", d, 1))
        time.sleep(0.5)

    avg = utils.get_average(ticks)
    print(avg)

    api.logout()


if __name__ == "__main__":
    main()
