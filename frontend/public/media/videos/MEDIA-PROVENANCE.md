# TaqaMind Supplied Web Media Provenance

The four web-optimized `.mp4` videos served at runtime from `/media/videos/` are extracted verbatim from the approved `TaqaMind_Media_Handover.zip` inside `TaqaMind_Frontend_Master_Design_Package.zip` and intentionally excluded from Git patches via `frontend/.gitignore`:

| Logical Master Asset | Supplied Web Filename | Bytes | Verified SHA-256 |
| :--- | :--- | ---: | :--- |
| `taqamind-brand-master.mp4` | `brand-720p.mp4` | `8,973,625` | `8fa8d6068041a326836c4857113ca48eaa10a712ebb051a57c12e31654386d4b` |
| `iron-master.mp4` | `iron-720p.mp4` | `11,757,433` | `2613fedf6bea240014fd63eb9e7b21303dca85fdc02c56747271f14a70bca332` |
| `food-beverage-master.mp4` | `food-beverage-720p.mp4` | `10,568,381` | `25897b70507beeeca9ebc695671e2b4384bb8119f330b6dd08ae562d3f6c1d7e` |
| `textile-master.mp4` | `textile-720p.mp4` | `9,156,328` | `3c307a8a6cd906c20d81350bfe6e48ad81ac4bd8f7b0150d0d9e307f7899c6d8` |

## Integrated playback set

Run the checksum check from the repository root after importing the approved media.

```text
36bdad9ea76c7d9ab065896386f893577ed9a2f69dfad5d604035b8b33acbbf7  frontend/public/media/videos/brand-720p-silent.mp4
8fa8d6068041a326836c4857113ca48eaa10a712ebb051a57c12e31654386d4b  frontend/public/media/videos/brand-720p.mp4
1a9c7f95fc309250d524375a72db12832d90c46fff7d324e9ea143f338f4daa3  frontend/public/media/videos/food-beverage-720p-silent.mp4
25897b70507beeeca9ebc695671e2b4384bb8119f330b6dd08ae562d3f6c1d7e  frontend/public/media/videos/food-beverage-720p.mp4
b8477ed5a179d1454e2a669b2f8bf3ebd97b13029358759111d7bd67ca72e438  frontend/public/media/videos/iron-720p-silent.mp4
2613fedf6bea240014fd63eb9e7b21303dca85fdc02c56747271f14a70bca332  frontend/public/media/videos/iron-720p.mp4
fcb2378bb38dd8b0ff8da897af6134d1d17ae5582bb5136f69645d45b4a25928  frontend/public/media/videos/textile-720p-silent.mp4
3c307a8a6cd906c20d81350bfe6e48ad81ac4bd8f7b0150d0d9e307f7899c6d8  frontend/public/media/videos/textile-720p.mp4
```
