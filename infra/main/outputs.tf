# None of these is secret; the app's config needs them (CAD-11).
output "api_url" {
  value = aws_apigatewayv2_stage.default.invoke_url
}

output "user_pool_id" {
  value = aws_cognito_user_pool.app.id
}

output "user_pool_client_id" {
  value = aws_cognito_user_pool_client.app.id
}
