import { Box, Heading, Row } from 'orca'

export function PanelSection({ title, accessory, children }) {
  return <Box background="card" border radius="md" padding="sm" paddingX="md" gap="sm">
    <Row justify="between" align="center" gap="xs" wrap>
      <Heading level={2}>{title}</Heading>
      {accessory}
    </Row>
    {children}
  </Box>
}

export function Actions({ children }) {
  return <Row align="center" gap="xs" wrap>{children}</Row>
}

export function FieldPair({ children }) {
  return <Box direction="row" gap="sm" wrap>
    {children.map((field, index) => <Box key={index} grow width={164} minWidth={0}>{field}</Box>)}
  </Box>
}
