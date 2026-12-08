import datetime

import pytest

from middlewared.utils.aws import canonical_query, sign_v4

# The AWS Signature Version 4 test suite, as botocore keeps it in tests/unit/auth/aws4_testsuite.
SUITE_KEYS = {
    "region": "us-east-1",
    "service": "service",
    "access_key": "AKIDEXAMPLE",
    "secret_key": "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
    "now": datetime.datetime(2015, 8, 30, 12, 36, tzinfo=datetime.UTC),
}


@pytest.mark.parametrize(
    "method,url,signature",
    [
        # get-vanilla
        ("GET", "https://example.amazonaws.com/", "5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"),
        # get-vanilla-query-order-key-case
        (
            "GET",
            "https://example.amazonaws.com/?Param2=value2&Param1=value1",
            "b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500",
        ),
        # post-vanilla
        ("POST", "https://example.amazonaws.com/", "5da7c1a2acd57cee7505fc6676e4e544621c30862966e37dddb68e92efbe5d6b"),
    ],
)
def test_aws_test_suite(method, url, signature):
    assert sign_v4(method, url, b"", **SUITE_KEYS)["authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        f"SignedHeaders=host;x-amz-date, Signature={signature}"
    )


def test_s3_get_bucket_lifecycle_example():
    # The GET Bucket Lifecycle example from the S3 documentation for Signature Version 4. It has a query key
    # without a value and the x-amz-content-sha256 header that S3 needs.
    headers = sign_v4(
        "GET",
        "https://examplebucket.s3.amazonaws.com/?lifecycle",
        b"",
        region="us-east-1",
        service="s3",
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        now=datetime.datetime(2013, 5, 24, tzinfo=datetime.UTC),
    )
    assert headers["authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;x-amz-content-sha256;x-amz-date, "
        "Signature=fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"
    )


def test_canonical_query():
    assert canonical_query("location") == "location="
    assert canonical_query("b=2&a=x y") == "a=x%20y&b=2"
