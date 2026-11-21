// Anam Clock: the page for this clock face in the Fitbit app on the phone.
//
// It holds the server address, the key and the message a tap sends, so none
// of them has to be written into the clock face's code. Change any of them
// here and the clock face uses the new value straight away, with no rebuild.
// The phone half (companion/index.js) reads them by these settingsKey names.

registerSettingsPage(({ settings }) => (
  <Page>
    <Section
      title={
        <Text bold align="center">
          Anam Clock
        </Text>
      }
      description={
        <Text>
          Enter the address of your Anam server and its key. The clock face
          sends nothing until both are filled in.
        </Text>
      }
    >
      <TextInput
        label="Anam address"
        title="Anam address"
        settingsKey="anam_address"
        placeholder="https://anam.example.com"
      />
      <TextInput
        label="Anam key"
        title="Anam key"
        settingsKey="anam_key"
        placeholder="paste the key"
      />
      <Text>
        {settings.anam_address && settings.anam_key
          ? "The address and key are saved."
          : "The address or the key is missing, so the clock face cannot reach the server yet."}
      </Text>
    </Section>
    <Section
      title={<Text bold>Message</Text>}
      description={
        <Text>
          The message a tap sends. Leave it empty to send "Thinking of you."
        </Text>
      }
    >
      <TextInput
        label="Message a tap sends"
        title="Message a tap sends"
        settingsKey="tap_message"
        placeholder="Thinking of you."
      />
    </Section>
  </Page>
));
