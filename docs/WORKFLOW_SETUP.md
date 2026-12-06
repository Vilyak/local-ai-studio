# ComfyUI workflow setup

The Workflow page connects Local AI Studio to a user-provided ComfyUI workflow.
The app ships **no workflow JSON and no node IDs**: node IDs depend on how
ComfyUI saved your graph, so they must be selected from your own file.

## Prerequisites

1. ComfyUI is installed and running locally, by default at
   `http://127.0.0.1:8188`.
2. The Wan 2.2 TI2V-5B text-to-video workflow works manually in ComfyUI on this
   machine (model files, VAE, text encoders, and sampler are already installed).
3. The workflow is a pure text-to-video graph. No input image, no
   image-to-video latent input, no reference image.

Local AI Studio does not install, modify, or launch ComfyUI.

## Export the workflow in API format

1. Open the working workflow in ComfyUI.
2. Use **Workflow -> Save (API Format)** (older builds: **Save (API Format)** in
   the menu). This produces a flat JSON object mapping node IDs to nodes.
3. Save it as `config/workflow_api.json` in this repository, or anywhere else
   and enter that path on the Workflow page.

Do not use the regular **Save** format: it contains a `nodes`/`links` graph that
ComfyUI's `/prompt` endpoint does not accept. The app rejects it with an
"API format" error.

The original workflow file is only read; the app never rewrites it.

## Configure the connection

`config/settings.yaml`:

```yaml
comfyui:
  url: http://127.0.0.1:8188
  workflow_api_path: config/workflow_api.json
  workflow_mapping_path: config/workflow_mapping.json
```

The URL must stay on the local machine. The app only talks to this URL over
HTTP; it never executes code from the workflow JSON.

## Map nodes in the UI

Start the app, open **Workflow**, and:

1. Click **Test connection** and confirm the ComfyUI version and device appear.
2. Enter the API workflow path. The page loads and lists every node and input.
   Linked inputs are marked with their source node.
3. Fill in the mapping:
   - **Positive prompt**: the node and literal text input that receives the
     clip prompt (usually the positive `CLIPTextEncode`).
   - **Negative prompt**: optional, but recommended for Wan.
   - **Video latent**: the node that owns the frame count, and optionally width
     and height. Select the literal numeric inputs (for example the latent
     `length`, `width`, `height` inputs of your graph).
   - **Sampler**: the node that owns the seed and its literal seed input.
4. Click **Validate mapping**, then **Save mapping** when valid.

The mapping is stored in `config/workflow_mapping.json`. The file is
human-readable and contains node IDs from your workflow only. Re-run validation
after changing the workflow in ComfyUI.

Saving the mapping also writes the workflow API path to `config/settings.yaml`,
so the render queue uses the same workflow file. The Settings page can change
the URL and workflow paths later; see `SETTINGS.md`.

## What validation checks

- Every mapped node exists in the workflow.
- Every mapped input exists on that node and is a literal value, not a link to
  another node. If an input is linked, the app reports the source node and asks
  you to map the node that owns the literal value instead.
- The positive and negative prompt inputs are strings; frame, width, height, and
  seed inputs are numeric.
- The video latent node is connected to the sampler, and the prompt nodes are on
  the sampler/latent path.
- Width and height are positive multiples of 16.
- The frame count follows the Wan pattern `4n+1` (61, 121, 181, 241) and does
  not exceed 241 frames per clip.
- The workflow serializes to strict JSON.

## Video output frame rate

Set the workflow's video-output node (for example `CreateVideo`) to **24 fps**.
The app writes the clip's frame count into the mapped latent node, but it does
not rewrite an FPS input inside your workflow. A 16 fps workflow produces a
16 fps file, which fails assembly verification for a 24 fps project.

The official Wan 2.2 TI2V-5B template already uses 24 fps and a 121-frame
latent. The app can raise the length to 241 for the experimental 10-second
profile; validate that on your GPU before queueing a series.

## Strict text-to-video enforcement

The active generation path is the sampler node plus everything it depends on.
On that path the app rejects:

- image loader nodes (for example `LoadImage`) and other class names containing
  `LoadImage`/`ImageLoad`;
- non-empty image inputs on other nodes.

Disconnected image loaders are ignored, so a leftover unused node does not block
the workflow. Latent inputs such as `latent_image` are not treated as image
inputs. A node named like an image-to-video latent is not rejected by its class
name alone; its actual inputs are inspected.

## Mapping file shape

The app writes the file; you normally do not edit it by hand. The structure is:

```json
{
  "workflow_name": "wan_t2v",
  "positive_prompt": {"node_id": "<your node id>", "input_name": "text"},
  "negative_prompt": {"node_id": "<your node id>", "input_name": "text"},
  "video_latent": {
    "node_id": "<your node id>",
    "frame_input_name": "length",
    "width_input_name": "width",
    "height_input_name": "height"
  },
  "sampler": {"node_id": "<your node id>", "seed_input_name": "seed"}
}
```

`width_input_name` and `height_input_name` are optional. `negative_prompt` may
be `null` if the workflow has no negative prompt input; clip negative prompts
are then ignored with a log warning.

## Troubleshooting

- **Workflow file not found**: check the path. Relative paths are resolved from
  the app folder.
- **Not valid JSON / API format**: re-export with **Save (API Format)**.
- **Node ... does not exist**: the mapping was saved for a different workflow;
  re-map.
- **Input ... does not exist**: the workflow changed; available input names are
  listed in the error.
- **... is connected to node ...**: map the node that owns the literal input
  instead of the linked consumer.
- **... loads an image ...**: remove the image dependency or use a T2V-only
  graph.
- **ComfyUI is not reachable**: start ComfyUI, verify the URL, and check that
  nothing else occupies the port.

## Current limitations

- The Workflow page only inspects, validates, maps, and prepares prompts.
  Rendering is handled by the Phase 3 queue; see `RENDERING.md`.
- One ComfyUI generation at a time is enforced by the render queue.
- The app never installs custom nodes or model files. Missing nodes/models are
  ComfyUI configuration issues.
