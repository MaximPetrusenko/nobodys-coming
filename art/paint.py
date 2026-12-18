"""Paint sci-fi base structures over the shape guides with FLUX.2 klein 4B (mflux), loading the model once.
usage: <mflux python> paint.py NAME[:SEED] ...   (no names = everything not painted yet)
The guide fixes camera angle, position and size; the shared prompt wording fixes the look."""
import pathlib, sys, time
from PIL import Image
from mflux.models.common.config.model_config import AVAILABLE_MODELS
from mflux.models.common.resolution.config_resolution import ConfigResolution
from mflux.models.flux2.variants import Flux2KleinEdit

ART = pathlib.Path(__file__).resolve().parent
MODEL = str(pathlib.Path.home() / ".cache/huggingface/mflux-local/flux2-klein-4b-mflux-q4")  # fetched by fetch.py
SIZE = 768  # sprites are shrunk well below this on the map; 1024 takes about three times as long
UNIT_SIZE = 512  # units are tiny on the map

ACCENT = {"pager": "bright orange-red", "chat": "teal green", "scale": "pale bone-white", "silent": "violet purple", "mark": "cobalt blue"}
DESC = {
    "barracks": "a long low armoured crew barracks bunker with a ribbed curved roof, a heavy sliding door, a row of small lit windows and a short antenna mast",
    "warehouse": "a blocky cargo depot hangar with a large roller shutter door, roof vents and a few stacked cargo containers beside it",
    "house": "a small compact relay station module with a little radar dish and a beacon light on its roof",
    "keep": "a heavy armoured data vault, a squat fortified bunker with thick buttresses, a massive round vault door and cooling fins on top",
    "gatepost": "a tall narrow sentry pylon tower with a domed sensor head and a short antenna on top",
    "workshop": "an industrial machine workshop with a tall exhaust stack, pipes and a wide open garage door",
    "clock": "a tall slim command spire with one large round glowing chronometer dial near the top and an antenna",
    "tower": "a steel lattice watchtower on four legs with an open railed platform on top and a small pennant",
    "command": "a large command centre headquarters with a broad armoured base, a raised control deck with a band of lit windows, two radar dishes and a tall antenna mast",
    "dropship": "a squat armoured cargo dropship aircraft seen in flight, with four round engine pods at its corners, a cockpit canopy and landing skids",
    "gate": "a fortified base gate, a thick armoured wall with an open passage through the middle and a pylon tower at each end",
}
SCENERY = {
    "tree": "a cluster of jagged dark rock spires with a few glowing pale-blue crystals growing from it",
    "mountain": "a rugged dark rocky outcrop with cracked boulders",
}
CRATE = {"error": "bright red", "warning": "amber yellow", "info": "steel blue"}
FIGURE = {
    "worker": "a base worker in an orange hazard suit and a yellow hard hat",
    "visitor": "a civilian colonist in a plain pale grey jacket and trousers",
    "courier": "a messenger in a blue uniform with a shoulder bag",
    "tech": "a technician in a white lab coat",
    "logger": "a forester in green overalls and a cap",
    "monster": "a hostile alien swarm creature: a hunched six-legged insectoid beast with a spiked black and dark teal chitin carapace, claws and glowing acid-green eyes",
    "guard": "an armoured base guard in dark blue combat armour and a helmet, holding a rifle, standing watch, seen from the front",
}
WALK = {"se": "walking toward the lower right of the picture, seen from the front", "ne": "walking away toward the upper right of the picture, seen from behind"}
# the model gives a creature a face unless told plainly that its head is out of sight
BACK = {"monster": "crawling away toward the upper right of the picture, seen from directly behind: only the spiked back of its carapace, its rump and its hind legs show, the head is hidden behind the body, no face, no eyes"}
DRIVE = {"se": "driving toward the lower right of the picture, cab leading, seen from its front three-quarter",
         "ne": "driving away toward the upper right of the picture, cab leading, seen from its rear three-quarter"}
GROUND = ("Top-down orthographic game terrain texture: dark charcoal-brown cracked dry dirt with fine gravel and a few small flat stones,"
          " evenly spread, uniform flat lighting, no shadows, no objects, no horizon, fills the whole frame.")

def prompt(name):
    kind, _, route = name.partition("-")
    tail = (" Pre-rendered 3D sprite for a 1990s science-fiction real-time strategy game, chunky and gritty, crisp detail, lit from the upper left."
            " Seen from the same high isometric three-quarter camera angle, the same size and in the same place as the placeholder."
            " Plain flat pure magenta background, no ground, no cast shadow, no text, no logo.")
    view = name.rsplit("-", 1)[-1]
    if kind == "truck":
        bed = "an open flatbed loaded with strapped olive and rust cargo crates" if "full" in name else "an empty open flatbed"
        return (f"Replace the simple placeholder blocks with one small rugged cargo hauler truck with a yellow cab and {bed}, {DRIVE[view]}."
                f" Worn painted steel, chunky tyres, small lights.{tail}")
    if kind in FIGURE:
        return f"Replace the simple placeholder block with exactly one tiny game unit: {FIGURE[kind]}, full body{', ' + (BACK.get(kind, WALK[view]) if view == 'ne' else WALK[view]) if view in WALK else ''}.{tail}"
    if kind == "crate":
        return (f"Replace the simple placeholder block with exactly one sealed armoured metal cargo crate painted {CRATE[route]},"
                f" with reinforced dark steel corners, a hazard stripe and one small glowing status light.{tail}")
    if kind in SCENERY:
        return f"Replace the simple placeholder shape with {SCENERY[kind]}.{tail}"
    return (f"Replace the simple placeholder building with {DESC[kind]}."
            f" Dark gunmetal and worn steel plating with rivets, panel lines, vents, pipes and small glowing lights."
            f" The roof and several large armour panels are painted {ACCENT[route or 'mark']}.{tail}")

def size(name):
    return UNIT_SIZE if name.split("-")[0] in FIGURE or name.startswith(("truck", "crate")) else SIZE

def guide(name):
    n = size(name)
    small = ART / "guides" / f"_{n}" / f"{name}.png"
    if not small.exists():
        small.parent.mkdir(exist_ok=True)
        Image.open(ART / "guides" / f"{name}.png").resize((n, n), Image.LANCZOS).save(small)
    return small

if __name__ == "__main__":
    todo = sys.argv[1:] or [p.stem for p in sorted((ART / "guides").glob("*.png")) if not (ART / "raw" / p.name).exists()] + \
        ([] if (ART / "raw" / "ground.png").exists() else ["ground"])
    family = tuple(k for k in AVAILABLE_MODELS if k.startswith("flux2-") and k != "flux2-klein-4b")
    config = ConfigResolution.resolve_restricted(MODEL, "flux2-klein-4b", model_path=MODEL, extra_keys=family, base_model="flux2-klein-4b")
    model = Flux2KleinEdit(model_config=config, quantize=None, model_path=MODEL)
    for arg in todo:
        name, _, seed = arg.partition(":")
        started = time.time()
        ground = name == "ground"
        image = model.generate_image(seed=int(seed or 7), prompt=GROUND if ground else prompt(name), width=size(name), height=size(name), guidance=1.0,
                                     image_paths=[] if ground else [guide(name)], num_inference_steps=4, scheduler="flow_match_euler_discrete")
        out = ART / "raw" / f"{name}.png"
        out.unlink(missing_ok=True)  # mflux never overwrites: it would save a repaint as <name>_1.png
        image.save(path=str(out), export_json_metadata=False)
        print(f"{name}: {time.time() - started:.0f} s", flush=True)
