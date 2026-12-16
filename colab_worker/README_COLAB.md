# Running the free GPU worker on Google Colab

The worker gives the agent image generation, image editing and short video on a
free Colab T4. It is a separate process: the agent only needs its public URL.

## Step 1 - open Colab on a GPU runtime

Go to <https://colab.research.google.com>, create a notebook, then
**Runtime -> Change runtime type -> T4 GPU -> Save**.

## Step 2 - install and start the server

Upload `gpu_server.py` with the Colab file browser (left sidebar, upload icon),
then run this in a cell (about three minutes the first time):

```python
!pip install -q fastapi uvicorn diffusers transformers accelerate safetensors imageio imageio-ffmpeg
!curl -sL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared
!chmod +x /usr/local/bin/cloudflared
```

Then, in a second cell, start the server with a public tunnel:

```python
import subprocess, time
subprocess.Popen(["python", "-c", "import uvicorn; from gpu_server import app; uvicorn.run(app, host='0.0.0.0', port=8000)"])
time.sleep(8)
!cloudflared tunnel --url http://localhost:8000
```

## Step 3 - copy the URL into `.env`

The tunnel prints a URL like `https://something-something.trycloudflare.com`.
Put it in `.env`:

```
COLAB_WORKER_URL=https://something-something.trycloudflare.com
```

Check it from the agent side with the media bridge's `health` action, then ask
for an image:

```json
{"action": "generate_image", "prompt": "a 3D render of a human liver, studio light"}
```

## Notes

- The first request after a cold start downloads a model (1-4 GB) and can take
  several minutes. Later requests in the same session reuse the loaded pipeline.
- Free Colab disconnects after a few idle hours and the tunnel URL changes each
  time: restart the two cells and update `COLAB_WORKER_URL`.
- Nothing here is paid: Colab T4, public Hugging Face models, no API keys.
