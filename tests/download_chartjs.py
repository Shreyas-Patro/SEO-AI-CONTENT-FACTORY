"""Run once to embed Chart.js locally so the report has no external deps."""
import urllib.request, os
url = "https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"
out = os.path.join(os.path.dirname(__file__), "_chartjs.min.js")
print(f"Downloading Chart.js to {out}...")
urllib.request.urlretrieve(url, out)
print(f"Done. ({os.path.getsize(out)//1024} KB)")
