/*
 * H D T E X . C P P
 * HD texture override for 3D and terrain textures (MACH_HD_TEXTURES); see hdtex.hpp.
 */

#include "render/internal/hdtex.hpp"

#include <cctype>
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <vector>
#include <sys/stat.h>
#include <unistd.h>

namespace
{
	typedef std::vector<std::string> Comps;

	// Lexically normalised absolute components; false if ".." climbs above "/".
	bool normalise(const std::string& path, const std::string& cwd, Comps* out)
	{
		std::string full = path;
		for (size_t i = 0; i != full.size(); ++i)
			if (full[i] == '\\')
				full[i] = '/';
		if (full.empty() || full[0] != '/')
		{
			if (cwd.empty() || cwd[0] != '/')
				return false;
			full = cwd + "/" + full;
		}
		out->clear();
		std::string cur;
		for (size_t i = 0; i <= full.size(); ++i)
		{
			const char c = i < full.size() ? full[i] : '/';
			if (c != '/')
			{
				cur += c;
				continue;
			}
			if (cur == "..")
			{
				if (out->empty())
					return false;
				out->pop_back();
			}
			else if (!cur.empty() && cur != ".")
				out->push_back(cur);
			cur.clear();
		}
		return true;
	}

	bool sameComponent(const std::string& a, const std::string& b)
	{
		if (a.size() != b.size())
			return false;
		for (size_t i = 0; i != a.size(); ++i)
			if (std::tolower((unsigned char)a[i]) != std::tolower((unsigned char)b[i]))
				return false;
		return true;
	}

	// Strip prefix's components from path's; true if prefix is a proper prefix.
	bool stripPrefix(Comps* path, const std::string& prefix, const std::string& cwd)
	{
		if (prefix.empty())
			return false;
		Comps pre;
		if (!normalise(prefix, cwd, &pre) || pre.size() >= path->size())
			return false;
		for (size_t i = 0; i != pre.size(); ++i)
			if (!sameComponent(pre[i], (*path)[i]))
				return false;
		path->erase(path->begin(), path->begin() + pre.size());
		return true;
	}

	const char* envValue(const char* name)
	{
		const char* v = getenv(name);
		return (v && *v) ? v : NULL;
	}

	bool isDirectory(const std::string& p)
	{
		struct stat st;
		return !p.empty() && stat(p.c_str(), &st) == 0 && S_ISDIR(st.st_mode);
	}

	// The HD root in use, or "" when off. MACH_HD_TEXTURES names it; "off", "0" or "none"
	// disables it. Unset, the default is an "hd" folder in the asset root (MACH_ROOT, else the
	// working directory) when one exists: `make hd` builds it there, locally, from the user's
	// own copy of the game, so no upscaled art is distributed.
	const std::string& hdRootSetting()
	{
		static std::string value;
		static bool done = false;
		if (done)
			return value;
		done = true;
		const char* v = envValue("MACH_HD_TEXTURES");
		if (v)
		{
			const std::string s(v);
			if (s != "off" && s != "0" && s != "none")
				value = s;
			return value;
		}
		const char* mr = envValue("MACH_ROOT");
		const std::string candidate = std::string(mr ? mr : ".") + "/hd";
		if (isDirectory(candidate + "/models"))
			value = candidate;
		return value;
	}

	std::string realPath(const std::string& p)
	{
		char buf[PATH_MAX];
		return realpath(p.c_str(), buf) ? std::string(buf) : std::string();
	}

	std::string currentDirectory()
	{
		char buf[PATH_MAX];
		return getcwd(buf, sizeof(buf)) ? std::string(buf) : std::string();
	}

	// Canonical absolute form of a directory: realpath if it exists, else lexical.
	std::string absoluteDirectory(const std::string& dir, const std::string& cwd)
	{
		const std::string real = realPath(dir);
		if (!real.empty())
			return real;
		Comps c;
		if (!normalise(dir, cwd, &c))
			return "";
		std::string out;
		for (size_t i = 0; i != c.size(); ++i)
			out += "/" + c[i];
		return out.empty() ? "/" : out;
	}

	struct Config
	{
		bool on;
		bool log;
		std::string root;      // canonical MACH_HD_TEXTURES
		std::string machRoot;  // MACH_ROOT as given (relative to the start directory)
		std::string machRootReal;
		std::string startDir;

		Config(): on(!hdRootSetting().empty()), log(envValue("MACH_HD_TEXTURES_LOG") != NULL) {}

		void init()
		{
			startDir = currentDirectory();
			root = absoluteDirectory(hdRootSetting(), startDir);
			const char* mr = envValue("MACH_ROOT");
			if (mr)
			{
				machRoot = mr;
				machRootReal = absoluteDirectory(mr, startDir);
			}
			const bool isDir = isDirectory(root);
			const char* env = envValue("MACH_HD_TEXTURES");
			std::cerr << "[HDTEX] enabled: " << root
			          << (env ? " (MACH_HD_TEXTURES=" + std::string(env) + ")"
			                  : std::string(" (default hd folder; MACH_HD_TEXTURES=off to disable)"))
			          << std::endl;
			if (!isDir)
				std::cerr << "[HDTEX] warning: " << root
				          << " is not a directory; every texture loads its original" << std::endl;
		}
	};

	Config& config()
	{
		static Config c;
		static bool initialised = false;
		if (c.on && !initialised)
		{
			initialised = true;
			c.init();
		}
		return c;
	}
}

// static
bool RenIHdTex::enabled()
{
	return !hdRootSetting().empty();
}

// static
bool RenIHdTex::logEachTexture()
{
	return enabled() && config().log;
}

// static
std::string RenIHdTex::relativeOverride(const std::string& texturePath, const std::string& machRoot,
                                        const std::string& cwd)
{
	Comps comps;
	if (!normalise(texturePath, cwd, &comps) || comps.empty())
		return "";
	if (!stripPrefix(&comps, machRoot, cwd) && !stripPrefix(&comps, cwd, cwd))
		return "";

	std::string rel;
	for (size_t i = 0; i != comps.size(); ++i)
	{
		if (i)
			rel += '/';
		rel += comps[i];
	}
	for (size_t i = 0; i != rel.size(); ++i)
		rel[i] = (char)std::tolower((unsigned char)rel[i]);

	const std::string ext = ".bmp";
	if (rel.size() <= ext.size() || rel.compare(rel.size() - ext.size(), ext.size(), ext) != 0)
		return "";
	rel.replace(rel.size() - ext.size(), ext.size(), ".png");
	return rel;
}

// static
bool RenIHdTex::overridePath(const std::string& texturePath, std::string* pngPath)
{
	if (!enabled())
		return false;
	const Config& c = config();
	const std::string cwd = currentDirectory();

	// MACH_ROOT as given (relative ones against the start directory), then its realpath; the
	// texture path as given, then its realpath (symlinked asset dirs).
	std::string rel;
	const std::string roots[2] = { c.machRoot.empty() ? std::string() :
	                                   (c.machRoot[0] == '/' ? c.machRoot : c.startDir + "/" + c.machRoot),
	                               c.machRootReal };
	for (int r = 0; r != 2 && rel.empty(); ++r)
		rel = relativeOverride(texturePath, roots[r], cwd);
	if (rel.empty())
	{
		const std::string real = realPath(texturePath);
		for (int r = 0; r != 2 && rel.empty() && !real.empty(); ++r)
			rel = relativeOverride(real, roots[r], cwd);
	}
	if (rel.empty())
	{
		reportFallback(texturePath, "path not under MACH_ROOT or the working directory");
		return false;
	}

	const std::string candidate = c.root + (c.root.size() && c.root[c.root.size() - 1] == '/' ? "" : "/") + rel;
	std::ifstream probe(candidate.c_str(), std::ios::binary);
	if (!probe.good())
	{
		if (c.log)
			std::cerr << "[HDTEX] original " << rel << std::endl;
		return false;
	}

	*pngPath = candidate;
	return true;
}

// static
void RenIHdTex::reportOverride(const std::string& texturePath, int width, int height, bool mipmaps)
{
	if (logEachTexture())
		std::cerr << "[HDTEX] override " << texturePath << " " << width << "x" << height
		          << (mipmaps ? " mipmapped" : " no-mipmaps") << std::endl;
}

// static
void RenIHdTex::reportFallback(const std::string& texturePath, const std::string& why)
{
	std::cerr << "[HDTEX] fallback to original " << texturePath << ": " << why << std::endl;
}

/* End HDTEX.CPP ****************************************************/
