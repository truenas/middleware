S3_READ = {
    "GetObject",
    "GetObjectTagging",
    "GetObjectAcl",
    "GetBucketAcl",
    "GetBucketPolicy",
    "ListBucket",
    "GetBucketLocation",
    "ListBucketMultipartUploads",
    "ListMultipartUploadParts",
    "ListAllMyBuckets",
}
S3_WRITE = {
    "PutObject",
    "PutObjectTagging",
    "DeleteObjectTagging",
    "AbortMultipartUpload",
    "ListMultipartUploadParts",
    "ListAllMyBuckets",
}


def s3_grant(value):
    # Older clients only know presets, so show the smallest one that covers the list.
    if isinstance(value["access"], list):
        actions = set(value["access"])
        value["access"] = "READONLY" if actions <= S3_READ else "WRITEONLY" if actions <= S3_WRITE else "READWRITE"
    return value


upgrade = {
    # `recursive` also destroyed clones
    "ZFSResourceDestroyArgsData": lambda value: value | {"destroy_clones": value["recursive"]},
}
downgrade = {
    "S3GrantEntry": s3_grant,
    "SMBEntry": lambda value: value | {"aapl_extensions": True, "multichannel": True},
    "TruesearchDatasetStatus": lambda value: value | {"served": value["state"] == "READY", "last_directory_pass": None},
}
