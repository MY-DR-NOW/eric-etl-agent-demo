"""Eric's watch layer: reads operational metadata about the ETL, checks it, and keeps a decision log.

Nothing here touches the pipeline, a database or the network. It only reads a local copy of the audit's event file.
"""
