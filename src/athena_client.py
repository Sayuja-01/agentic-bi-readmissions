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

INT_TYPES = {"tinyint", "smallint", "integer", "int", "bigint"}
FLOAT_TYPES = {"float", "real", "double", "decimal"}


def _convert(value, athena_type):
    # Athena returns every value as a string; a missing VarCharValue means NULL.
    if value is None:
        return None
    try:
        if athena_type in INT_TYPES:
            return int(value)
        if athena_type in FLOAT_TYPES:
            return float(value)
        if athena_type == "boolean":
            return value.lower() == "true"
    except ValueError:
        pass
    return value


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
        client.stop_query_execution(QueryExecutionId=query_id)
        raise TimeoutError("Athena query timed out")

    paginator = client.get_paginator("get_query_results")
    columns, types = [], []
    rows = []
    for page_num, page in enumerate(paginator.paginate(QueryExecutionId=query_id)):
        page_rows = page["ResultSet"]["Rows"]
        if page_num == 0:
            col_info = page["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]
            columns = [c["Name"] for c in col_info]
            types = [c["Type"].lower() for c in col_info]
            # SELECT results repeat the column names as the first row of page 1.
            if page_rows and [c.get("VarCharValue") for c in page_rows[0]["Data"]] == columns:
                page_rows = page_rows[1:]
        for row in page_rows:
            values = [col.get("VarCharValue") for col in row["Data"]]
            rows.append(tuple(_convert(v, t) for v, t in zip(values, types)))

    return columns, rows
