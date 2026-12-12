/*
 * H D T E X . H P P
 * HD texture override for 3D and terrain textures (MACH_HD_TEXTURES).
 */

#ifndef _RENDER_HDTEX_HPP
#define _RENDER_HDTEX_HPP

#include <string>

// The HD root is MACH_HD_TEXTURES=<dir> when set ("off", "0" or "none" disable it), else the
// asset root's "hd" folder (MACH_ROOT/hd, or ./hd) when it exists; `make hd` builds that folder.
// With an HD root, RenITexBody::read looks for
// <dir>/<path of the texture relative to the asset root, lower case, .bmp -> .png> and, if it
// exists and is a valid power-of-two image of at most 2048x2048, uploads it instead of the
// original bitmap (straight RGBA). The texture keeps its original .bmp name and its name-based
// transparency, so leaf-name sharing, logos.dat race sets, sorting and persistence are
// unchanged. Any failure falls back to the original bitmap. When the variable is unset nothing
// here runs beyond one cached getenv.
//
// At the first texture, <dir> and MACH_ROOT are made absolute (relative to the working
// directory) and canonical (realpath), and one "[HDTEX] enabled: <dir>" line (plus a warning if
// <dir> does not exist) goes to stderr. MACH_HD_TEXTURES_LOG=1 also prints one line per texture.
// tools/upscale/audit.py mirrors relativeOverride() and checks it against this code.
class RenIHdTex
{
public:
	// True when an HD root is in use (see above; read once).
	static bool enabled();
	static bool logEachTexture();

	// The override file for a texture path as given to RenITexBody::read, or false.
	static bool overridePath(const std::string& texturePath, std::string* pngPath);

	// Pure path rule (no environment, no file system). Returns the override path relative to
	// the HD root, or "" if the texture has none:
	//   backslashes -> '/'; a relative texture path or machRoot is taken relative to cwd
	//   (which must be absolute); empty and "." components are dropped and ".." removes the
	//   previous one (lexically; ".." above "/" -> ""); the path must then start with machRoot,
	//   or else with cwd (compared case-insensitively), which is stripped; the result is
	//   lower-cased and must end in ".bmp", which becomes ".png".
	static std::string relativeOverride(const std::string& texturePath, const std::string& machRoot,
	                                    const std::string& cwd);

	static void reportOverride(const std::string& texturePath, int width, int height, bool mipmaps);
	static void reportFallback(const std::string& texturePath, const std::string& why);
};

#endif

/* End HDTEX.HPP ****************************************************/
