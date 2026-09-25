#version 330

// Can't moj_import in things used during startup, when resource packs don't exist.
// This is a copy of dynamicimports.glsl and projection.glsl
layout(std140) uniform DynamicTransforms {
    mat4 ModelViewMat;
    vec4 ColorModulator;
    vec3 ModelOffset;
    mat4 TextureMat;
};
layout(std140) uniform Projection {
    mat4 ProjMat;
};

in vec3 Position;
in vec4 Color;

out vec4 vertexColor;

// ---------------------------------------------------------------------------
//  DozyGens: restyle the scoreboard and tab list backgrounds.
//
//  Neither has a texture. Both are flat untextured quads the game fills in code, so no
//  resource pack can retexture them - hence a shader.
//
//  An earlier pass gated on Position.z, copying the range Nexo uses. That range is from
//  1.21.1 and 1.21.6, and Minecraft has since moved GUI rendering off z-offset
//  layering, so the test was false for every quad and the shader did nothing. This
//  identifies them by WHAT THEY ARE - a translucent dark fill - narrowed by where they
//  land on screen.
//
//  Removing them outright left white text sitting on open sky, which is worse than
//  vanilla's grey. So they are RECOLOURED instead, to the same violet the containers
//  use, at an opacity chosen for text contrast rather than subtlety.
// ---------------------------------------------------------------------------

// The panel colour. Matches the container theme: near-black violet.
// Raise the fourth number for a more solid panel, lower it for a subtler one.
const vec4 SCOREBOARD_TINT = vec4(0.086, 0.067, 0.145, 0.78);
const vec4 TABLIST_TINT    = vec4(0.086, 0.067, 0.145, 0.72);

// Set either to true to remove that background entirely instead of tinting it.
const bool REMOVE_SCOREBOARD = false;
const bool REMOVE_TABLIST    = false;

// Set to false to leave a background exactly as vanilla draws it.
const bool STYLE_SCOREBOARD = true;
const bool STYLE_TABLIST    = true;

// Diagnostic. Matching quads turn bright magenta, so you can see what is being caught.
const bool DEBUG_SHOW_MATCHES = false;

void main() {
    gl_Position = ProjMat * ModelViewMat * vec4(Position, 1.0);

    vertexColor = Color;

    // Both backgrounds are near-black and partly transparent. Opaque panels, coloured
    // elements and anything textured go through other pipelines or fail this outright.
    bool darkFill = Color.r < 0.20 && Color.g < 0.20 && Color.b < 0.20
            && Color.a > 0.05 && Color.a < 0.95;

    // The sidebar hugs the right edge, vertically centred.
    bool inScoreboard = gl_Position.x > 0.25 && gl_Position.x <= 1.05
            && gl_Position.y > -0.60 && gl_Position.y < 0.60;

    // The player list sits across the top, centred.
    bool inTabList = gl_Position.y > 0.42 && gl_Position.y < 2.0
            && gl_Position.x > -1.05 && gl_Position.x < 1.05;

    if (darkFill && STYLE_SCOREBOARD && inScoreboard) {
        if (DEBUG_SHOW_MATCHES) {
            vertexColor = vec4(1.0, 0.0, 1.0, 1.0);
        } else if (REMOVE_SCOREBOARD) {
            vertexColor.a = 0.0;
        } else {
            vertexColor = SCOREBOARD_TINT;
        }
    } else if (darkFill && STYLE_TABLIST && inTabList) {
        if (DEBUG_SHOW_MATCHES) {
            vertexColor = vec4(1.0, 0.0, 1.0, 1.0);
        } else if (REMOVE_TABLIST) {
            vertexColor.a = 0.0;
        } else {
            vertexColor = TABLIST_TINT;
        }
    }
}
