# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Industry-standard folder structure with src/ layout
- Comprehensive Python 2026-compliant .gitignore
- LICENSE file (MIT)
- CHANGELOG.md following Keep a Changelog format
- Organized documentation in docs/ directory
- Structured tests/ directory with integration subdirectory
- Package __init__.py files for proper Python packaging
- Build system configuration (PEP 517/518)

### Changed
- Migrated source code to src/modbus_relay_control/
- Reorganized CLI code into cli/ subdirectory
- Moved utilities to utils/ subdirectory
- Updated pyproject.toml for src layout
- Updated test paths in pytest configuration
- Updated ruff src paths for new structure
- Moved documentation files to docs/{audit,planning,deployment}/
- Moved scripts to scripts/ directory
- Moved configuration to config/ directory

## [0.2.0] - 2026-01-17

### Added
- Functional programming design with immutable data structures
- Type-safe Protocol-based abstractions
- Proper logging and error handling
- MQTT bridge functionality
- Production deployment guides
- Comprehensive documentation

### Features
- Modbus RTU relay control
- CLI interface for relay management
- MQTT integration
- Serial port discovery
- systemd service support

## [0.1.0] - Initial Release

### Added
- Basic relay control functionality
- Modbus RTU communication
- Command-line interface

[Unreleased]: https://github.com/your-org/modbus-relay-control/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/your-org/modbus-relay-control/releases/tag/v0.2.0
[0.1.0]: https://github.com/your-org/modbus-relay-control/releases/tag/v0.1.0
