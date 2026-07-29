# Iraq Spray Drone — Developer Makefile
# Usage: make <target>

.PHONY: help install install-dev clean lint format test test-unit test-integration sitl docker-up docker-down deploy

# ============ Default ============
.DEFAULT_GOAL := help

help: ## Show this help
	@echo "Iraq Smart Agriculture Drone #01 — Make Targets"
	@echo "================================================"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

# ============ Install ============
install: ## Install production dependencies
	pip install -e ".[jetson]"

install-dev: ## Install development dependencies
	pip install -e ".[dev]"
	pre-commit install
	@echo "✅ Dev environment ready. Run 'make test' to verify."

# ============ Cleanliness ============
clean: ## Remove build artifacts & cache
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name .pytest_cache -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name .mypy_cache -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name .ruff_cache -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	rm -rf build/ dist/ *.egg-info/ htmlcov/ .coverage

# ============ Code Quality ============
lint: ## Run linters (ruff + mypy)
	ruff check companion-computer/src companion-computer/tests
	mypy companion-computer/src/drone

format: ## Auto-format code
	ruff format companion-computer/src companion-computer/tests
	ruff check --fix companion-computer/src companion-computer/tests

# ============ Testing ============
test: ## Run all tests with coverage
	pytest

test-unit: ## Run only unit tests
	pytest -m unit

test-integration: ## Run integration tests (needs SITL running)
	pytest -m integration

test-sitl: ## Run SITL tests
	pytest -m sitl

# ============ SITL (Software-in-the-Loop) ============
sitl: ## Start ArduPilot SITL in Docker for testing
	@echo "🚁 Starting ArduPilot SITL (Octocopter X8)..."
	docker-compose -f docker-compose.sitl.yml up -d
	@echo "✅ SITL running on UDP port 14550"
	@echo "   Connect with: mavproxy.py --master=udp:127.0.0.1:14550"

sitl-stop: ## Stop SITL
	docker-compose -f docker-compose.sitl.yml down

# ============ Docker ============
docker-up: ## Start the full stack (Redis + Postgres + companion)
	docker-compose up -d
	@echo "✅ Stack running. Access API at http://localhost:8000"

docker-down: ## Stop the full stack
	docker-compose down

docker-logs: ## Tail logs
	docker-compose logs -f

# ============ Run Locally ============
run-bridge: ## Run the MAVLink bridge (requires FC connected or SITL)
	drone-bridge --port /dev/ttyTHS1 --baud 921600

run-api: ## Run the FastAPI ground-station API
	uvicorn drone.api.server:app --host 0.0.0.0 --port 8000 --reload

run-vision: ## Run the AI vision pipeline
	drone-vision --camera 0 --model models/yolov8s_pests_v1.pt

# ============ Documentation ============
docs-serve: ## Serve documentation locally
	mkdocs serve

docs-build: ## Build documentation site
	mkdocs build

# ============ Deployment to Jetson ============
deploy: ## Deploy to a Jetson over SSH (set JETSON_HOST env var)
	@if [ -z "$(JETSON_HOST)" ]; then echo "Set JETSON_HOST=user@ip"; exit 1; fi
	rsync -avz --exclude='.git' --exclude='__pycache__' --exclude='.venv' \
		./ $(JETSON_HOST):~/drone-01/
	ssh $(JETSON_HOST) "cd ~/drone-01 && make install"
	@echo "✅ Deployed to $(JETSON_HOST)"

# ============ Safety ============
safety-check: ## Run all safety-critical tests + linters
	@echo "🛡️  Running safety-critical checks..."
	ruff check companion-computer/src/drone/safety
	ruff check companion-computer/src/drone/spray_controller
	mypy --strict companion-computer/src/drone/safety
	pytest companion-computer/tests -m "unit" -k "safety or spray"
	@echo "✅ All safety checks passed."
