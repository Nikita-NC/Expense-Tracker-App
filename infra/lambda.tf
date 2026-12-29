data "aws_caller_identity" "me" {}

data "archive_file" "report" {
  type        = "zip"
  output_path = "/tmp/report_lambda.zip"
  source {
    filename = "index.py"
    content  = <<-PY
      def handler(event, context):
          for record in event["Records"]:
              obj = record["s3"]["object"]
              print("New report:", obj["key"], obj["size"], "bytes")
    PY
  }
}

resource "aws_lambda_function" "report" {
  function_name    = "expense-report-logger"
  role             = "arn:aws:iam::${data.aws_caller_identity.me.account_id}:role/LabRole"
  runtime          = "python3.13"
  handler          = "index.handler"
  filename         = data.archive_file.report.output_path
  source_code_hash = data.archive_file.report.output_base64sha256
}

resource "aws_lambda_permission" "s3" {
  statement_id   = "AllowS3"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.report.function_name
  principal      = "s3.amazonaws.com"
  source_arn     = "arn:aws:s3:::${aws_s3_bucket.files.bucket}"
  source_account = data.aws_caller_identity.me.account_id
}

resource "aws_s3_bucket_notification" "report" {
  bucket = aws_s3_bucket.files.bucket
  lambda_function {
    lambda_function_arn = aws_lambda_function.report.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "reports/"
  }
  depends_on = [aws_lambda_permission.s3]
}
