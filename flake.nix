{
  description = "infinity_filesystem development environment";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
    in {
      devShells = forAllSystems (system:
        let
          pkgs = import nixpkgs { inherit system; };
        in {
          default = pkgs.mkShell {
            packages = [ pkgs.uv pkgs.fuse3 ];
            shellHook = ''
              # mfusepy 通过 ctypes 加载 libfuse，必须在启动 Python 前设置。
              export LD_LIBRARY_PATH=${pkgs.lib.makeLibraryPath [ pkgs.fuse3 ]}''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
            '';
          };
        });

      formatter = forAllSystems (system: nixpkgs.legacyPackages.${system}.nixfmt);
    };
}
