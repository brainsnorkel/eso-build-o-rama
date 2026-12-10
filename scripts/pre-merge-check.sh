#!/bin/bash
# Pre-merge check script - Run this before merging to main
#
# Usage:
#   ./scripts/pre-merge-check.sh [output-dir] [--update PREFIX]
#
# output-dir is an output root (checks <output-dir>/<current update>/ and the
# root pages) or an update directory. Extra arguments go to deployment_check.py.
# PYTHON picks the interpreter (default python3).
#
# Example:
#   ./scripts/pre-merge-check.sh output-dev
#   PYTHON=python3.14 ./scripts/pre-merge-check.sh output-dev --update u50

set -e  # Exit on error

# output-dir is the first argument unless that is an option (e.g. --update u50
# on its own), as deployment_check.py's own default would apply.
OUTPUT_DIR="output-dev"
if [ $# -gt 0 ] && [[ "$1" != -* ]]; then
    OUTPUT_DIR="$1"
    shift
fi
PYTHON="${PYTHON:-python3}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Empty outside a git checkout (for example a git-archive export) instead of
# stopping 'set -e' there
CURRENT_BRANCH=$(git -C "$REPO_ROOT" branch --show-current 2>/dev/null || true)

echo ""
echo "╔════════════════════════════════════════════════════════════════╗"
echo "║              PRE-MERGE TO MAIN - SANITY CHECK                  ║"
echo "╚════════════════════════════════════════════════════════════════╝"
echo ""
echo "Current branch: $CURRENT_BRANCH"
echo "Output directory: $OUTPUT_DIR"
echo "Python: $PYTHON"
echo ""

# Step 1: Check if output directory exists
if [ ! -d "$OUTPUT_DIR" ]; then
    echo "⚠️  Output directory '$OUTPUT_DIR' not found"
    echo ""
    read -p "Generate test build? (y/n) " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        echo ""
        echo "🔨 Generating test build (Aetherian Archive)..."
        (cd "$REPO_ROOT" && "$PYTHON" -m src.eso_build_o_rama.main --trial-id 1)
    else
        echo ""
        echo "❌ Cannot run checks without generated output"
        exit 1
    fi
fi

# Step 2: Run deployment check
echo ""
echo "🔍 Running deployment readiness check..."
echo "────────────────────────────────────────────────────────────────"
echo ""

# 'if !' so a failure reaches the banner below instead of stopping 'set -e'
if ! "$PYTHON" "$REPO_ROOT/scripts/deployment_check.py" "$OUTPUT_DIR" "$@"; then
    echo ""
    echo "╔════════════════════════════════════════════════════════════════╗"
    echo "║                    ❌ CHECK FAILED                             ║"
    echo "╚════════════════════════════════════════════════════════════════╝"
    echo ""
    echo "Please fix the issues before merging to main."
    echo ""
    exit 1
fi

# Step 3: Success
echo ""
echo "╔════════════════════════════════════════════════════════════════╗"
echo "║                    ✅ ALL CHECKS PASSED                        ║"
echo "╚════════════════════════════════════════════════════════════════╝"
echo ""
echo "You can safely merge to main:"
echo ""
echo "  git checkout main"
echo "  git merge $CURRENT_BRANCH"
echo "  git push origin main"
echo ""

exit 0
