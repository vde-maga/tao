#!/bin/sh
cd "$(dirname "$0")" || exit 1
PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  printf '\n  A preparar o programa. Isto só acontece na primeira vez.\n\n'
  if command -v curl >/dev/null 2>&1; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
  else
    wget -qO- https://astral.sh/uv/install.sh | sh
  fi
fi
if ! uv run --frozen --no-dev tao; then
  printf '\n  O programa não arrancou. Veja se tem internet e tente outra vez.\n'
  printf '  Carregue em Enter para fechar. '
  read -r _
fi
