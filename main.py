import yaml
import shioaji as sj
from shioaji.data import Ticks
from pathlib import Path

def main():
    config_path = Path(__file__).parent.joinpath("config.yaml")
    with config_path.open("r") as file:
        config = yaml.load(file, yaml.SafeLoader)

    api = sj.Shioaji()
    accounts =  api.login(config["first_key"], config["secret_key"])

    ticks = api.ticks(
        contract=api.Contracts.Stocks["2330"], 
        date="2023-01-16",
        query_type=sj.constant.TicksQueryType.LastCount,
        last_cnt=4,
    )
    print(isinstance(ticks, Ticks))

    api.logout()

if __name__ == "__main__":
    main()