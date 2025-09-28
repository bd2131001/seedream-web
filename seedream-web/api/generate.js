export default async function handler(req, res) {
  if (req.method !== "POST") {
    return res.status(405).json({ error: "Method not allowed" });
  }

  try {
    const { prompt, n = 3, size = "2K" } = req.body || {};
    if (!prompt) return res.status(400).json({ error: "prompt is required" });

    const arkResp = await fetch("https://ark.cn-beijing.volces.com/api/v3/images/generations", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${process.env.SEEDREAM_API_KEY}`
      },
      body: JSON.stringify({
        model: "seedream-4-0-250828",
        prompt,
        n,
        response_format: "url",
        size,
        stream: false,
        watermark: true
      })
    });

    const data = await arkResp.json();
    res.status(arkResp.ok ? 200 : arkResp.status).json(data);
  } catch (e) {
    console.error(e);
    res.status(500).json({ error: "Proxy request failed" });
  }
}
