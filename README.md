# chat

Messages privés Instagram : fenêtre, ligne de commande et accès pour une IA.
Un seul fichier : `chat.exe`.

## Commandes

```
chat.exe                          ouvre la fenêtre (ou double-clic)
chat.exe connexion                se connecter
chat.exe liste                    conversations récentes, numérotées
chat.exe lire 1                   10 derniers messages de la conversation n°1
chat.exe lire 1 -n 30             30 derniers messages
chat.exe envoyer 1 "Salut"        répondre dans la conversation n°1
chat.exe envoyer @pseudo "Salut"  écrire à quelqu'un
chat.exe deconnexion              se déconnecter
```

`--discret` (sur `lire`) : pas de « Vu ». `--json` : sortie JSON.

## IA (MCP)

Se connecter une fois, puis :

```
claude mcp add chat -s user -- "C:\Users\sano\Desktop\Projet\chat\chat.exe" mcp
```

Claude Desktop, dans `%APPDATA%\Claude\claude_desktop_config.json` :

```json
{ "mcpServers": { "chat": { "command": "C:\\Users\\sano\\Desktop\\Projet\\chat\\chat.exe", "args": ["mcp"] } } }
```

`mcp --lecture-seule` : l'IA lit mais n'envoie pas. Elle voit `[photo]`,
`[vidéo]` ou `[message vocal]`, jamais le contenu.
