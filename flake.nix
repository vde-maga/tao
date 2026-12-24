{
  description = "Top Anime Openings video generator";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            python312
            uv
            git
            cacert
            ffmpeg
            ruff
          ];

          env = {
            PYTHONNOUSERSITE = "1";
            # The ffmpeg that comes with imageio-ffmpeg does not run on NixOS.
            IMAGEIO_FFMPEG_EXE = "${pkgs.ffmpeg}/bin/ffmpeg";
          };

          shellHook = ''
            unset PYTHONPATH

            export UV_CACHE_DIR="$PWD/.cache/uv"
            mkdir -p "$UV_CACHE_DIR"

            echo "tao development shell"
            echo ""
            echo "Common commands:"
            echo "  uv sync --all-groups"
            echo "  uv run tao"
            echo "  uv run pytest"
            echo "  ruff format ."
            echo "  ruff check ."
            echo "  uv run mypy src"
            echo ""
            echo "Pre-commit is isolated:"
            echo "  nix develop .#precommit -c pre-commit run --all-files"
          '';
        };

        devShells.precommit = pkgs.mkShell {
          packages = with pkgs; [
            git
            ruff
            pre-commit
          ];

          shellHook = ''
            echo "tao pre-commit shell"
            echo ""
            echo "Run:"
            echo "  pre-commit run --all-files"
          '';
        };
      }
    );
}
