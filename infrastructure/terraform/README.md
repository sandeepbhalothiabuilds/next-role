# AWS pilot foundation

This module creates isolated encryption, private artifact storage, versioning/lifecycle, SQS/DLQ, encrypted ECR repositories, an ECS cluster with container insights, encrypted CloudWatch log groups, Cognito public-client PKCE foundations, and a managed database secret.

It intentionally does not create a publicly reachable production workload by itself. Environment-specific VPC/subnets, RDS PostgreSQL/pgvector, ALB/WAF, ECS task/service sizing, DNS/certificates, backup policy, alarms, budgets, and CI deployment roles must be supplied and approved for the target AWS organization before `terraform apply`. This prevents an unreviewed sample topology from being mistaken for a production security baseline.
