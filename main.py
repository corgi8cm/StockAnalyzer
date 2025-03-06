import yaml
import shioaji as sj
from pathlib import Path
from tqdm import tqdm

from src import utils, parser


def main():
    # url_twse = "https://www.twse.com.tw/exchangeReport/MI_INDEX?type=ALL&date=20240301&response=json"
    # codes = utils.get_stock_codes_from_url(url_twse)

    date = "2025-03-06"

    config_path = Path(__file__).parent.joinpath("config.yaml")
    with config_path.open("r") as file:
        config = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(config["first_key"], config["secret_key"])

    codes = utils.get_code_rank(api, utils.Rank.Volume, 200)
    
    p = parser.GoldenCross(api)
    golden_cross_codes = []
    for code in tqdm(codes):
        if p.is_cross(code, date, 50, 200):
            golden_cross_codes.append(code)

    print(golden_cross_codes)

    api.logout()


if __name__ == "__main__":
    main()
