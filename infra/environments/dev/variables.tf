# Development Environment Variables

variable "cluster_enabled" {
  description = "Create the VPC, EKS cluster, workload identities and the Glue catalog with its scheduled crawlers. false keeps only the persistent foundation (KMS, S3, ECR and the ECR publisher) between test windows."
  type        = bool
  default     = true
}

variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "vpc_cidr" {
  description = "CIDR block for VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "public_subnet_count" {
  description = "Number of public subnets"
  type        = number
  default     = 2
}

variable "private_subnet_count" {
  description = "Number of private subnets"
  type        = number
  default     = 2
}

variable "enable_nat_gateway" {
  description = "Enable NAT Gateway for private subnets"
  type        = bool
  default     = true
}

variable "node_egress_cidrs" {
  description = "Extra CIDR blocks allowed in EKS node egress (corporate ranges, VPC peering, etc.). VPC CIDR is always included."
  type        = list(string)
  default     = []
}

variable "kubernetes_version" {
  description = "Kubernetes version"
  type        = string
  default     = "1.37"
}

variable "node_group_instance_types" {
  description = "List of instance types for the EKS Node Group"
  type        = list(string)
  default     = ["t3.large"]
}

variable "node_group_desired_size" {
  description = "Desired number of nodes"
  type        = number
  default     = 3
}

variable "node_group_max_size" {
  description = "Maximum number of nodes"
  type        = number
  default     = 3
}

variable "node_group_min_size" {
  description = "Minimum number of nodes"
  type        = number
  default     = 1
}

# ------------------------------------------------------------------------------
# Optional GPU Node Group Variables
# ------------------------------------------------------------------------------
variable "enable_gpu_node_group" {
  description = "Enable GPU node group for NVIDIA workloads (e.g., training with CUDA)"
  type        = bool
  default     = false
}

variable "gpu_node_group_instance_types" {
  description = "GPU instance types (g4dn.xlarge = cheapest with 1 GPU, p3.2xlarge = V100, p4d = A100)"
  type        = list(string)
  default     = ["g4dn.xlarge"]
}

variable "gpu_node_group_desired_size" {
  description = "Desired number of GPU nodes"
  type        = number
  default     = 0
}

variable "gpu_node_group_max_size" {
  description = "Maximum number of GPU nodes"
  type        = number
  default     = 2
}

variable "gpu_node_group_min_size" {
  description = "Minimum number of GPU nodes"
  type        = number
  default     = 0
}
variable "github_repository" {
  type        = string
  description = "GitHub owner/repository allowed to publish platform images"
  default     = "JoseJulianMosqueraFuli/E2E-EKS-GitOps"
}

variable "github_oidc_provider_arn" {
  type        = string
  description = "Existing account GitHub OIDC provider; null creates it in dev and reuses it in staging/prod"
  default     = null
}

variable "endpoint_public_access" {
  description = "Expose the EKS API endpoint publicly, limited to public_access_cidrs. Keep false unless an operator needs access without a VPN."
  type        = bool
  default     = false
}

variable "public_access_cidrs" {
  description = "Operator CIDRs, such as a single /32, allowed on the public EKS endpoint. Required when endpoint_public_access is true."
  type        = list(string)
  default     = []
}
