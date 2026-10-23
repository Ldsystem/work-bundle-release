# Optional sprint settings v1

Bootstrap v1 and workspace metadata v4 may contain a top-level `sprint` block:

```yaml
sprint:
  schema_version: 1
  enabled: false
```

The independent `sprint-settings` schema owns this closed subdocument. Omission
means available, not automatic capture. Effective availability is global AND
workspace availability; false at either scope wins. Invalid or unknown settings
disable this optional feature with a local diagnostic. They are not an ordinary
workspace, specification or execution gate.

One shared resolver serves CLI and GUI consumers without opening history. Policy
controls new sprint-group writes and explicit history append only. Retained reads,
archive and selected cleanup remain available, as do agendas and existing flows.

`wb.py set-sprint-enabled --scope global|workspace --enabled true|false` updates
only the selected mapping, preserves unrelated YAML and compares captured current
bytes before atomic publication. Existing unsupported settings are not reset.
Bootstrap refresh preserves the nested mapping, including false, in normal and
forced operation. Control-plane migration preserves this portable block. No outer
metadata version change or absent-block rewrite is required.
