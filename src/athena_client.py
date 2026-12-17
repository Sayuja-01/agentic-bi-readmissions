"""
Athena query client, runs SQL against the S3-hosted dataset via Amazon
Athena, instead of local SQLite. Returns the same (columns, rows) shape
as the original sqlite3-based run_sql(), so the rest of the pipeline
doesn't need to change its expectations.
"""

import time
import boto3

ATHENA_DATABASE = "hrrp_navigator"
ATHENA_OUTPUT_LOCATION = "s3://sayuja-hrrp-navigator-data/athena-results/"
ATHENA_REGION = "us-east-2"


def run_athena_query(sql: str, poll_interval=1.0, timeout=60):
    client = boto3.client("athena", region_name=ATHENA_REGION)

    response = client.start_query_execution(
        QueryString=sql,
        QueryExecutionContext={"Database": ATHENA_DATABASE},
        ResultConfiguration={"OutputLocation": ATHENA_OUTPUT_LOCATION},
    )
    query_id = response["QueryExecutionId"]

    waited = 0.0
    while waited < timeout:
        status = client.get_query_execution(QueryExecutionId=query_id)
        state = status["QueryExecution"]["Status"]["State"]
        if state == "SUCCEEDED":
            break
        if state in ("FAILED", "CANCELLED"):
            reason = status["QueryExecution"]["Status"].get("StateChangeReason", "Unknown error")
            raise RuntimeError(f"Athena query failed: {reason}")
        time.sleep(poll_interval)
        waited += poll_interval
    else:
        raise TimeoutError("Athena query timed out")

    result = client.get_query_results(QueryExecutionId=query_id)
    rows_data = result["ResultSet"]["Rows"]

    columns = [col.get("VarCharValue", "") for col in rows_data[0]["Data"]]
    rows = []
    for row in rows_data[1:]:
        rows.append(tuple(col.get("VarCharValue", None) for col in row["Data"]))

    return columns, rows
