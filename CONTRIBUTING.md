# Contributing to asxshorts

Thank you for your interest in contributing to asxshorts! This guide will help you get started.

## Getting Started

### Prerequisites

- Python 3.11 or higher
- Git
- [`uv`](https://docs.astral.sh/uv/) (recommended) or `pip`

### Development Setup

1. **Fork and Clone**

   ```bash
   git clone https://github.com/YOUR_USERNAME/asxshorts.git
   cd asxshorts
   ```

2. **Create Development Environment**

   Using `uv` (recommended):

   ```bash
   uv sync --extra dev --extra pandas --extra polars
   ```

   Or using `venv` and `pip`:

   ```bash
   # Create virtual environment
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate

   # Install in development mode
   pip install -e ".[dev,pandas,polars]"
   ```

3. **Verify Setup**
   ```bash
   make lint
   make type-check
   make test
   ```

## How to Contribute

### Reporting Issues

- Use GitHub Issues for bug reports and feature requests
- Include Python version, OS, and steps to reproduce
- Provide minimal code examples when possible

### Making Changes

1. **Create a branch**

   ```bash
   git checkout -b feature/your-feature-name
   ```

2. **Make your changes**

   - Write tests for new functionality
   - Follow existing code style
   - Add type hints where appropriate

3. **Test your changes**

   ```bash
   make lint
   make type-check
   make test
   make pre-commit
   ```

4. **Commit your changes**
   - Follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `chore:`, `test:`, `ci:`)

5. **Submit a Pull Request**
   - Describe what your changes do
   - Reference any related issues
   - Ensure tests pass

## Code Style

- Follow PEP 8
- Use type hints for function signatures
- Write docstrings for public functions
- Keep line length under 88 characters

## Testing

Run the test suite with:

```bash
pytest
```

Add tests for any new functionality in the `tests/` directory.

## Questions?

Feel free to open an issue for any questions about contributing!
