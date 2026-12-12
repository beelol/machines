// Standalone driver for the engine's MACH_HD_TEXTURES path rule (src/libdev/render/hdtex.cpp),
// so tools/upscale/audit.py can compare its Python mirror with the real C++ code.
//
//   c++ -std=c++11 -I include/libdev tools/upscale/hdtex_check.cpp src/libdev/render/hdtex.cpp -o hdtex-check
//   printf '%s\t%s\t%s\n' <texture path> <MACH_ROOT> <cwd> | ./hdtex-check     -> one result per line
//   printf '%s\n' <texture path> | MACH_HD_TEXTURES=... MACH_ROOT=... ./hdtex-check --resolve
//       -> the engine wrapper (overridePath: env, canonicalisation, file probe): PNG path or "-"
#include "render/internal/hdtex.hpp"

#include <iostream>
#include <string>

int main(int argc, char** argv)
{
	std::string line;
	if (argc > 1 && std::string(argv[1]) == "--resolve")
	{
		while (std::getline(std::cin, line))
		{
			std::string png;
			std::cout << (RenIHdTex::overridePath(line, &png) ? png : std::string("-")) << '\n';
		}
		return 0;
	}
	while (std::getline(std::cin, line))
	{
		const size_t a = line.find('\t');
		const size_t b = a == std::string::npos ? a : line.find('\t', a + 1);
		if (b == std::string::npos)
		{
			std::cout << "!bad-input" << '\n';
			continue;
		}
		std::cout << RenIHdTex::relativeOverride(line.substr(0, a), line.substr(a + 1, b - a - 1),
		                                         line.substr(b + 1)) << '\n';
	}
	return 0;
}
