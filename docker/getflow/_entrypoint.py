import json, os, sys
import traceback

# now that we run in a virtual environment within our Docker container,
# also need to point at this or qgis.core can't be imported...
sys.path.insert(0,"/usr/lib/python3/dist-packages")

import uuid as uuidlib

import boto3
from qgis.core import *


def loggy(s):
    msg = f"[DOCKER_GETFLOW_DEBUG]: {s}"
    print(msg)

# Output safe for viewing on the frontend!
def loggy_safe(msg):
    if "\n" in msg:
        msg = msg.replace("\n", "\n[_$]")
    msg = f"[_$] {msg}"
    print(msg)

INCOMING_TOKEN_ENV_KEY = "TASK_TOKEN_ENV_VARIABLE"
STORAGE_BUCKET_NAME_KEY = "STORAGE_BUCKET_NAME"
SCENARIO_ID_KEY = "TRIM_SCENARIO_ID.$"
RUN_AS = "TRIM_QGIS_RUN_AS.$"

loggy(f"QUICK SHIM FOR GETFLOW, SETTING DB CREDS, CORRECT REORDERING!")

loggy(f"MAKE SECRET CLiENT...")
secrets_client = boto3.client('secretsmanager')
loggy(f"got if: {secrets_client}")

response = secrets_client.get_secret_value(
    SecretId='pytrim/database/credentials'
)

secret_data = json.loads(response['SecretString'])

engine = os.getenv('DB_ENGINE')
if engine == 'mysql':
    engine = 'mysql+pymysql'
elif engine == 'postgres':
    engine = 'postgresql+psycopg2'

# put stuff into environment variables...
os.environ["SQLALCHEMY_DATABASE_URI"] = (
    f"{engine}://"
    + f"{secret_data['username']}:{secret_data['password']}"
    + f"@{os.getenv('DB_HOSTNAME')}:{os.getenv('DB_PORT')}"
    + f"/{os.getenv('DB_NAME')}"
)

from getflow import run_getflow_v13, run_getflow_v13_for_scenario_id
from trim_db import ScenarioService, ParameterService
from trim_core.algorithms.NLCD_Vegetation.nlcd_tabulate import NLCDLandUse
from trim_frontend import create_app


loggy(f"QUICK SHIM END!")

try:
    os.remove("saved_output.json")
except:
    pass

class DockerGetflowEntryPoint:
    def __init__(self):
        loggy(f"DockerGetflowEntryPoint.__init__()")

    def task_fail(self, err_msg):
        traceback.print_exc()
        loggy_safe(err_msg)
        if self.task_token:
            try:
                boto3.client('stepfunctions').send_task_failure(
                    taskToken=self.task_token,
                    error=f"{self.run_as.title()}Error",
                    cause=err_msg
                )
            except Exception as e:
                loggy(f"ERROR during task_fail: {e}")
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)

    def attempt_task_conclusion(self, output_data):
        loggy(f"Attemping task conclusion with '{self.task_token}' / {output_data}...")
        try:
            client = boto3.client('stepfunctions')
            client.send_task_success(
                taskToken=self.task_token,
                output=json.dumps(output_data)
            )
        except Exception as e:
            loggy(f"ERROR DURING ATTEMPT_TASK_CONCLUSION: {e}")
        loggy("past  task conclusion!")

    # when used on AWS in a StepFunction/ECS flow, we get the input data from the environment.
    # Additionally, inn the StepFunction the scenario id actually has a $ in the name; I cannot figure out a way
    # to replicate that in local testing. So we search for both.
    def get_input_data_from_environment(self):
        self.task_token = os.getenv(INCOMING_TOKEN_ENV_KEY)
        self.storage_bucket_name = os.getenv(STORAGE_BUCKET_NAME_KEY)
        self.scenario_id = int(os.getenv(SCENARIO_ID_KEY, -1))
        self.run_as = os.getenv(RUN_AS, "getflow")

    def get_app_context(self):
        self.app = create_app()
        return self.app.app_context()

    def start_qgis(self):
        # h/t https://gis.stackexchange.com/questions/348140/qgis-3-10-python-ide-application-path-not-initialized
        # see also https://docs.qgis.org/3.28/en/docs/pyqgis_developer_cookbook/index.html
        loggy_safe("Setting up qgs application/path/initialization...")
        sys.path.append("/usr/share/qgis/python/plugins")
        qgs = QgsApplication([], False)
        QgsApplication.setPrefixPath("/usr/bin/qgis", True)
        QgsApplication.initQgis()

        loggy_safe("Initializing processing plugins...")
        import processing
        from processing.core.Processing import Processing
        Processing.initialize()

        loggy_safe("Initializing saga...")
        # this seems promising:
        # https://gis.stackexchange.com/a/456180
        # you need to unzip processing_saga_nextgen in your plugins dir...see Dockerfile
        from processing_saga_nextgen.saga_nextgen_plugin import SagaNextGenAlgorithmProvider
        provider = SagaNextGenAlgorithmProvider()
        provider.loadAlgorithms()
        QgsApplication.processingRegistry().addProvider(provider=provider)
        return qgs

    def launch_helper(self, scenario_id):
        try:
            loggy_safe("Running getflow...")
            saved_outputs, percent_matrix_df = run_getflow_v13_for_scenario_id(scenario_id)
            loggy_safe(f"Getflow run complete, percent flow matrix generated")
        except Exception as e:
            self.task_fail(f"Getflow run failed: {e}")

        try:
            loggy_safe("Uploading results to s3...")
            bucket, paths, presigned_urls = None, [], []
            bucket, paths, presigned_urls = self.upload_results_to_s3(saved_outputs)
            loggy_safe("Upload complete")
        except Exception as e:
            traceback.print_exc()      
            loggy_safe(f"Failed to save getflow results to s3, skipping...")      

        try:
            loggy_safe("Updating surface runoff matrix...")
            self.update_runoff_matrix(scenario_id, percent_matrix_df)
            loggy_safe("Surface runoff matrix updated")
        except Exception as e:
            self.task_fail(f"Failed to update surface runoff matrix with getflow results: {e}")

        return bucket, paths, presigned_urls

    def upload_results_to_s3(self, output_files):
        # write the data to the bucket
        s3_client = boto3.client("s3")
        loggy(output_files)

        presigned_urls = []
        full_keys = []
        errored = False
        for output_file in output_files:
            key_name = output_file.split(os.path.sep)[-1]

            loggy(f"output probe '{key_name}' is '{output_file}'")

            if output_file is not None and os.path.isfile(output_file) and os.path.exists(output_file):
                full_key = f"{self.uuid}/{key_name}"
                loggy(f"upload it to '{full_key}'...")
                loggy(f"file S3 URL is https://{self.storage_bucket_name}.s3.amazonaws.com/{full_key}")

                try:
                    s3_client.put_object(
                        Body=open(output_file, "rb"),
                        Bucket=self.storage_bucket_name,
                        Key=full_key
                    )

                    presigned_url = self.create_presigned_url(s3_client, self.storage_bucket_name, full_key)

                    presigned_urls.append(presigned_url)
                    full_keys.append(full_key)

                    # return self.storage_bucket_name, full_key, presigned_url
                except Exception as e:
                    loggy(f"ERROR WRITING DATA TO S3: {e}")
                    errored = True
            else:
                loggy(f"skip '{output_file}'; not found somehow?")
                errored = True

        if errored:
            raise RuntimeError("One or more uploads failed")
            #return None, None, None
        else:
            return self.storage_bucket_name, full_keys, presigned_urls
        
    def create_presigned_url(self, s3_client, bucket_name, object_name, expiration = 3600):
        from botocore.exceptions import ClientError
        """Generate a presigned URL to share an S3 object

        :param bucket_name: string
        :param object_name: string
        :param expiration: Time in seconds for the presigned URL to remain valid
        :return: Presigned URL as string. If error, returns None.
        """

        # Generate a presigned URL for the S3 object
        try:
            response = s3_client.generate_presigned_url('get_object',
                                                        Params={'Bucket': bucket_name,
                                                                'Key': object_name},
                                                        ExpiresIn=expiration)
        except ClientError as e:
            loggy(e)
            return None

        # The response contains the presigned URL
        return response

    def update_runoff_matrix(self, scenario_id, df):
        from decimal import Decimal
        import pandas as pd
        from trim_frontend.parcels.utils import handle_parcel_update
        from trim_frontend.parcels.defaults import get_general_params

        df.insert(0, 'sink', df.pop('SINK'))
        df[df.select_dtypes(include=['number']).columns] /= 100

        # We can skip water and air parcels
        scn = ScenarioService.get(scenario_id)
        pcls = {}
        for pcl in scn.parcels:
            parcel_type = get_general_params(pcl).get("parcelType")
            if "Water" in parcel_type or parcel_type == "Air Only":
                df = df.drop(index=pcl.name)
            else:
                pcls[pcl.name] = pcl

        precision = 4
        reader = df.to_dict('index')
        for sender, row in reader.items():
            row_total = [round(v, precision) for v in row.values()]
            row_total = round(sum(row_total), precision)
            if row_total == 0: continue
            elif row_total != 1:
                row_diff = round(Decimal(1.0000) - Decimal(row_total), precision)
                for k, v in row.items():
                    if k == "parcels" or k == 'sink' or v == 0: continue
                    after = round(row_diff + Decimal(v), precision)
                    df.at[sender, k] = float(after)
                    row[k] = after
                    break

        for sender, receivers in reader.items():
            loggy_safe(f"Updating for sender [{sender}]...")
            sender = pcls[sender]
            receiver_pcls = [f"ro_{k}" for k in receivers.keys()]
            receive_vals = [f"{float(Decimal(v))}" for v in receivers.values()]
            payload = {
                "id": sender.id,
                "field": "runoff_matrix_value",
                "sender": f"ro_{sender.name}",
                "receiver": ",".join(receiver_pcls),
                "ro_value": ",".join(receive_vals)
            }
            handle_parcel_update(sender, payload)
        
        metadata = ScenarioService.get_metadata(scn)
        metadata["has_getflow"] = True
        ParameterService.commit()

    def launch_landuse(self):
        try:
            loggy_safe("Running NLCD vegetation...")
            landuse_json = NLCDLandUse(scenario_id=self.scenario_id).run()

            metadata = ScenarioService.get_metadata(self.scenario_id)
            metadata["has_nlcd_landuse"] = True
            ParameterService.commit()

            loggy_safe("Run complete")
            return landuse_json
        except Exception as e:
            self.task_fail(f"Landuse run failed: {e}")

    def launch(self):
        loggy(f"DockerGetflowEntryPoint.launch()")
        self.uuid = str(uuidlib.uuid1())

        self.get_input_data_from_environment()

        loggy(f"uuid for this run is '{self.uuid}'; bucket is '{self.storage_bucket_name}'")
        loggy(f"Found task token '{self.task_token}' and bucket '{self.storage_bucket_name}' from environment")
        loggy_safe("App context attempt...")

        with self.get_app_context():
            scen = ScenarioService.get(self.scenario_id)
            loggy_safe(f"Loaded {scen} ({self.scenario_id})")

            qgs = self.start_qgis()

            if self.run_as == "landuse":
                landuse_json = self.launch_landuse()
                self.attempt_task_conclusion({"landuse": landuse_json})
            else:
                bucket, paths, presigned_urls = self.launch_helper(self.scenario_id)            
                self.attempt_task_conclusion({
                    "run_uuid": self.uuid,
                    "bucket": bucket,
                    "paths": paths,
                    "presigned_urls": presigned_urls
                })

            qgs.exitQgis()
            loggy_safe(f"{self.run_as} run complete! Surface runoff matrix updated for {scen} ({self.scenario_id})")

if __name__ == "__main__":
    ep = DockerGetflowEntryPoint()
    ep.launch()
