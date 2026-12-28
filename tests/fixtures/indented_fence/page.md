# Route reference

The Route resource.

```yaml
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: routes.example.com
spec:
  group: example.com
  names:
    kind: Route
  versions:
  - name: v1
    schema:
      openAPIV3Schema:
        type: object
        properties:
          spec:
            type: object
            properties:
              matches:
                description: |-
                  Matches select requests, for example:

                  ```
                  # Two matches
                  matches:
                  - path: /foo
                  ```

                  The first match wins.
                type: array
                items:
                  type: string
              timeouts:
                description: Timeouts of the route.
                type: string
```

## After the schema

Text after the schema.
