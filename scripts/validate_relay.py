import json
import os
import sys

def validate():
    schema_path = 'docs/data/relay.schema.json'
    data_path = 'docs/data/relay.json'
    
    if not os.path.exists(schema_path) or not os.path.exists(data_path):
        print("Missing schema or data file")
        sys.exit(1)
        
    with open(schema_path, 'r') as f:
        schema = json.load(f)
    with open(data_path, 'r') as f:
        data = json.load(f)
        
    # Minimal validation since we don't have jsonschema installed necessarily
    required = schema.get('required', [])
    for field in required:
        if field not in data:
            print(f"Missing required field: {field}")
            sys.exit(1)
            
    print("Validation passed (minimal check)")

if __name__ == "__main__":
    validate()
