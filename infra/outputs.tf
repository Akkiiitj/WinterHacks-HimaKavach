output "backend_url" {
  value = aws_apigatewayv2_api.http_api.api_endpoint
}

output "ec2_public_ip" {
  value = aws_instance.backend.public_ip
}