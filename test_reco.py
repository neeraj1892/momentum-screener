import sys
import os

from screener.config import load_config
from screener.recoanalyzer.importer.pipeline import ImportPipeline
from screener.recoanalyzer.repository import RecommendationRepository
from screener.data.providers import build_provider_stack

cfg = load_config()
repo = RecommendationRepository(cfg)
provider = build_provider_stack(cfg).primary
pipeline = ImportPipeline(cfg, repo, provider)

csv_content = """Stock name,Buy,Sell,Expected Return,Expected Time,Current Rate,Date First Update,AnyOther Update,Target Related Notes
Central Bank of India,36.89,47,27.41%,12 Months,30.99,12/7/2025,,
"""

with open("test.csv", "w") as f:
    f.write(csv_content)

source = pipeline.source_for("test.csv")
res = pipeline.preview(source, default_service="TestService")

print("Rows:")
for r in res["rows"]:
    print(r)

