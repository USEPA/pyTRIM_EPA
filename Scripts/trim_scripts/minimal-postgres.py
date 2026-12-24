from base import *

from trim_frontend.scenarios.utils import delete_scenario_contents

if __name__ == "__main__":
    scens = ScenarioService.get_all()
    trim_users = UserService.get_all()

    for scen in scens:
        if scen.id == 1: # default scenario
            continue
        try:
            logger.info(f"Deleting {scen}....")
            delete_scenario_contents(scen, logger)
        except Exception as e:
            print(f"Unable to delete {scen} {traceback.format_exc()}")

    logger.info(f"Deleting users....")
    for user in trim_users:
        if user.id == 1:
            continue
        try:
            UserService.delete(user)
        except Exception as e:
            print(f"Unable to delete {user} {traceback.format_exc()}")
