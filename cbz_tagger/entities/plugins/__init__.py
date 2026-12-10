# Import all plugins to trigger registration with @Plugins.register()
from cbz_tagger.entities.plugins.mdx import ChapterPluginMDX
from cbz_tagger.entities.plugins.mfi import ChapterPluginMFI
from cbz_tagger.entities.plugins.wbc import ChapterPluginWBC

__all__ = [
    "ChapterPluginMDX",
    "ChapterPluginMFI",
    "ChapterPluginWBC",
]
