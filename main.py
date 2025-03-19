import yaml
import shioaji as sj
import logging
from pathlib import Path
from tqdm import tqdm

from src import utils, retriever, parser

FORMAT = "%(asctime)s %(levelname)s: %(message)s"
logging.basicConfig(
    filename="main.log",
    encoding="utf-8",
    filemode="w",
    level=logging.INFO,
    format=FORMAT,
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def main():
    url_twse = "https://www.twse.com.tw/exchangeReport/MI_INDEX?type=ALL&date=20240301&response=json"
    codes = utils.get_stock_codes_from_url(url_twse)

    date = "2025-03-12"

    config_path = Path(__file__).parent.joinpath("config.yaml")
    with config_path.open("r") as file:
        config = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts = api.login(config["first_key"], config["secret_key"])

    all_day_reg = retriever.AllDay(api)
    period = 14
    for code in tqdm(codes):
        if len(code.code) > 4:
            continue

        try:
            all_day_reg.update(code.code, date, period)
        except AttributeError:
            logger.warning(
                f"AttributeError occur while updating {code.code} {code.name}. Abortion"
            )
            continue

    p = parser.RSI(all_day_reg)
    for code in codes:
        if len(code.code) > 4:
            continue

        logger.debug(f"Parse {code.code} {code.name}")
        if (
            p.momentum_strength_confirmation(code.code, period)
            == parser.MomentumStrengthConfirmation.POTENTIAL_BUYING_OPPORTUNITY
            and p.overbought_oversold_strategy(code.code, period)
            == parser.OverboughtOversoldStrategy.OTHERS
        ):
            logger.info(f"Match case: {code.code} {code.name}")

    # codes = utils.get_code_rank(api, utils.Rank.Volume, 200)

    # p = parser.GoldenCross(api)
    # golden_cross_codes = []
    # for code in tqdm(codes):
    #     if p.is_cross(code, date, 50, 200):
    #         golden_cross_codes.append(code)

    # print(golden_cross_codes)

    api.logout()


if __name__ == "__main__":
    main()
